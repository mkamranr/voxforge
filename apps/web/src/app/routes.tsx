import { Navigate, createHashRouter } from "react-router";

import { DictationOverlay } from "@/routes/DictationOverlay";
import { Dub } from "@/routes/Dub";
import { Gallery } from "@/routes/Gallery";
import { Jobs } from "@/routes/Jobs";
import { Narrate } from "@/routes/Narrate";
import { SectionPage } from "@/routes/SectionPage";
import { Settings } from "@/routes/Settings";
import { Synthesize } from "@/routes/Synthesize";
import { Transcribe } from "@/routes/Transcribe";
import { Voices } from "@/routes/Voices";

import { AppShell } from "./AppShell";
import { DEFAULT_PATH, SECTIONS } from "./navigation";

/**
 * Hash routing, not history routing.
 *
 * A packaged Tauri build loads from a custom protocol with no server to rewrite
 * unknown paths to index.html, so a history-router deep link 404s in the
 * desktop app while working perfectly in the dev server -- a bug that only
 * appears after packaging. Hash routing has no such asymmetry.
 */
/** Sections with a real screen behind them, as of M9. */
const BUILT: Record<string, React.JSX.Element | undefined> = {
  voices: <Voices />,
  synthesize: <Synthesize />,
  transcribe: <Transcribe />,
  jobs: <Jobs />,
  dub: <Dub />,
  narrate: <Narrate />,
  settings: <Settings />,
};

export const router = createHashRouter([
  {
    // The dictation overlay lives outside the shell. It renders in its own
    // Tauri window at a fixed small size, and the navigation rail and header
    // would leave no room for the thing it exists to show.
    path: "/dictate",
    element: <DictationOverlay />,
  },
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: <Navigate to={DEFAULT_PATH} replace /> },
      // Sections that have a screen get it; the rest still render
      // the empty state naming the milestone that fills them.
      ...SECTIONS.map((section) => ({
        path: section.path.slice(1),
        element: BUILT[section.id] ?? <SectionPage section={section} />,
      })),
      { path: "gallery", element: <Gallery /> },
      // Unknown paths go home rather than showing a dead end. There is nothing
      // useful to say about a route that does not exist in an app with six.
      { path: "*", element: <Navigate to={DEFAULT_PATH} replace /> },
    ],
  },
]);
