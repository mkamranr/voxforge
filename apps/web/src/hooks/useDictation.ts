import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Live dictation: microphone in, stabilising text out.
 *
 * Committed and tentative text are kept separate all the way to the caller,
 * because a UI that renders them identically appears to rewrite itself — which
 * is exactly what the backend's local-agreement design exists to prevent.
 */

export type DictationState = "idle" | "starting" | "listening" | "stopping" | "error";

export interface DictationResult {
  readonly state: DictationState;
  /** Agreed text. Will not change. */
  readonly committed: string;
  /** The model's current guess at the tail. May be revised. */
  readonly tentative: string;
  readonly recordedSeconds: number;
  readonly error: string | null;
  /** True whenever the microphone is actually open. Drives the indicator. */
  readonly listening: boolean;
  readonly start: () => void;
  readonly stop: () => void;
  readonly reset: () => void;
}

/** What the backend expects. Whisper works at 16 kHz. */
const TARGET_RATE = 16000;

/** ~256 ms at 16 kHz. Small enough to feel live, large enough not to spam. */
const FRAME_SAMPLES = 4096;

/**
 * Read a string out of an untyped message field.
 *
 * Server messages arrive as parsed JSON, so every field is `unknown`. Passing
 * one to `String()` would render an object as "[object Object]" and put that
 * in the transcript, which is worse than dropping it.
 */
function asString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asNumber(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function websocketUrl(path: string): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}${path}`;
}

/**
 * Resample by linear interpolation.
 *
 * Crude, and adequate: the destination is a speech model that resamples
 * internally anyway, and the alternative — pulling in a proper resampler — is
 * weight for accuracy Whisper will not notice. Doing it in the browser rather
 * than sending 48 kHz keeps the socket at a third of the bytes.
 */
function resample(input: Float32Array, from: number, to: number): Float32Array {
  if (from === to) return input;

  const ratio = from / to;
  const length = Math.floor(input.length / ratio);
  const output = new Float32Array(length);

  for (let index = 0; index < length; index += 1) {
    const position = index * ratio;
    const lower = Math.floor(position);
    const upper = Math.min(lower + 1, input.length - 1);
    const weight = position - lower;
    output[index] = (input[lower] ?? 0) * (1 - weight) + (input[upper] ?? 0) * weight;
  }
  return output;
}

function toPcm16(samples: Float32Array): ArrayBuffer {
  const buffer = new ArrayBuffer(samples.length * 2);
  const view = new DataView(buffer);
  for (let index = 0; index < samples.length; index += 1) {
    const clamped = Math.max(-1, Math.min(1, samples[index] ?? 0));
    view.setInt16(index * 2, Math.round(clamped * 32767), true);
  }
  return buffer;
}

export function useDictation(model = "base"): DictationResult {
  const [state, setState] = useState<DictationState>("idle");
  const [committed, setCommitted] = useState("");
  const [tentative, setTentative] = useState("");
  const [recordedSeconds, setRecordedSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const socketRef = useRef<WebSocket | null>(null);
  const contextRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);

  const teardown = useCallback(() => {
    // Every track stopped explicitly. Closing the AudioContext alone leaves
    // the microphone indicator lit in the OS, which is alarming and correct —
    // the device really would still be open.
    streamRef.current?.getTracks().forEach((track) => {
      track.stop();
    });
    streamRef.current = null;

    void contextRef.current?.close().catch(() => undefined);
    contextRef.current = null;

    socketRef.current = null;
  }, []);

  useEffect(() => teardown, [teardown]);

  const start = useCallback(() => {
    if (state === "listening" || state === "starting") return;

    setState("starting");
    setError(null);
    setCommitted("");
    setTentative("");
    setRecordedSeconds(0);

    void (async (): Promise<void> => {
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            channelCount: 1,
            echoCancellation: true,
            noiseSuppression: true,
          },
        });
      } catch (cause) {
        setState("error");
        setError(
          cause instanceof Error && cause.name === "NotAllowedError"
            ? "Microphone access was denied."
            : "No microphone is available.",
        );
        return;
      }

      streamRef.current = stream;

      const context = new AudioContext();
      contextRef.current = context;
      const source = context.createMediaStreamSource(stream);

      const socket = new WebSocket(websocketUrl("/v1/dictate"));
      socket.binaryType = "arraybuffer";
      socketRef.current = socket;

      socket.onopen = () => {
        socket.send(JSON.stringify({ sample_rate: TARGET_RATE, model }));
        setState("listening");
      };

      socket.onmessage = (event: MessageEvent<string>) => {
        const message: unknown = JSON.parse(event.data);
        if (typeof message !== "object" || message === null) return;
        const payload = message as Record<string, unknown>;

        if (payload["type"] === "partial") {
          setCommitted(asString(payload["committed"]));
          setTentative(asString(payload["tentative"]));
          setRecordedSeconds(asNumber(payload["recorded_seconds"]));
        } else if (payload["type"] === "final") {
          setCommitted(asString(payload["text"]));
          setTentative("");
          setState("idle");
          teardown();
        } else if (payload["type"] === "error") {
          setError(asString(payload["message"], "dictation failed"));
          setState("error");
          teardown();
        }
      };

      socket.onerror = () => {
        setError("Lost the connection to the backend.");
        setState("error");
        teardown();
      };

      /*
       * ScriptProcessorNode is deprecated in favour of AudioWorklet, and is
       * used here deliberately rather than by oversight.
       *
       * An AudioWorklet needs its processor fetched as a separate module at
       * runtime -- either a served file or a blob: URL -- and the Tauri CSP
       * (`default-src 'self'`) blocks the latter. Allowing blob: workers to
       * avoid one deprecated API would widen the CSP for the whole
       * application, which is a poor trade.
       *
       * The node is supported in every browser this ships to, and the work it
       * does per callback is a resample and a copy -- nowhere near enough to
       * cause the main-thread stalls the deprecation is about.
       *
       * Revisit when Tauri offers a first-class way to load a worklet, or when
       * the audio path grows heavy enough to need its own thread.
       */
      // eslint-disable-next-line @typescript-eslint/no-deprecated
      const processor = context.createScriptProcessor(FRAME_SAMPLES, 1, 1);
      // eslint-disable-next-line @typescript-eslint/no-deprecated
      processor.onaudioprocess = (event) => {
        if (socket.readyState !== WebSocket.OPEN) return;
        // eslint-disable-next-line @typescript-eslint/no-deprecated
        const input = event.inputBuffer.getChannelData(0);
        socket.send(toPcm16(resample(input, context.sampleRate, TARGET_RATE)));
      };

      source.connect(processor);
      // Connected to the destination with no gain: some browsers will not run
      // a ScriptProcessorNode that is not in the graph, and routing it to the
      // speakers unmuted would echo the speaker back at themselves.
      const silence = context.createGain();
      silence.gain.value = 0;
      processor.connect(silence);
      silence.connect(context.destination);
    })();
  }, [model, state, teardown]);

  const stop = useCallback(() => {
    if (socketRef.current?.readyState === WebSocket.OPEN) {
      setState("stopping");
      // The final transcript comes back over the socket after this, so the
      // socket stays open and teardown waits for it.
      socketRef.current.send(JSON.stringify({ type: "stop" }));
      streamRef.current?.getTracks().forEach((track) => {
        track.stop();
      });
    } else {
      setState("idle");
      teardown();
    }
  }, [teardown]);

  const reset = useCallback(() => {
    teardown();
    setState("idle");
    setCommitted("");
    setTentative("");
    setRecordedSeconds(0);
    setError(null);
  }, [teardown]);

  return {
    state,
    committed,
    tentative,
    recordedSeconds,
    error,
    listening: state === "listening",
    start,
    stop,
    reset,
  };
}
