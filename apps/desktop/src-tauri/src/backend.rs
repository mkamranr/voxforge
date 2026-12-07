//! Reaching the backend, which runs in Docker (ADR-018).
//!
//! Until M5 this module spawned the Python backend as a child process and held
//! its stdin as a parent-death pipe. Under ADR-018 the backend is a compose
//! stack -- an api container plus one container per engine -- and the shell no
//! longer owns a Python process at all. Its job shrinks to three questions:
//! is the backend up; if not, can it be started; and if it cannot, exactly why
//! not, in words the user can act on.
//!
//! The docker invocations themselves are in [`crate::docker`].

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde::Serialize;

pub use crate::docker::{classify_daemon, compose_stop, compose_up, daemon_info, Invocation};

/// Default loopback port. Must match `voxforge_core.config.DEFAULT_PORT`.
pub const DEFAULT_PORT: u16 = 8756;

/// The only address the backend is ever reachable on (spec §7). compose.yaml
/// publishes the api port on this address and nowhere else.
pub const LOOPBACK_HOST: &str = "127.0.0.1";

/// Overrides where the compose file is looked for.
pub const COMPOSE_FILE_ENV: &str = "VOXFORGE_COMPOSE_FILE";

/// Set to `1` to stop the stack when the main window closes. Off by default:
/// the stack is shared with the CLI and with a browser on the same machine,
/// and stopping it out from under them because a window closed is surprising.
pub const STOP_ON_QUIT_ENV: &str = "VOXFORGE_STOP_ON_QUIT";

/// What the shell knows about the backend, reported to the UI.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(tag = "state", content = "detail", rename_all = "kebab-case")]
pub enum Startup {
    /// The shell has not looked yet.
    NotChecked,
    /// Something was already answering on the port. The shell did nothing.
    AlreadyRunning,
    /// `docker compose up` is running. A first run builds images, which takes
    /// minutes, and the UI says so rather than looking hung.
    Starting,
    /// The shell started the stack.
    Started,
    /// No `docker` executable on `PATH`.
    DockerMissing,
    /// `docker` exists but its daemon is not answering.
    DockerStopped,
    /// No compose file was found to start.
    NoComposeFile,
    /// Starting failed; carries the end of docker's own explanation.
    Failed(String),
}

/// Resolve the port from `VOXFORGE_PORT`, falling back to [`DEFAULT_PORT`].
///
/// An unparseable or out-of-range value falls back rather than failing: a typo
/// in an environment variable should not prevent the app from starting.
#[must_use]
pub fn resolve_port(raw: Option<&str>) -> u16 {
    raw.and_then(|value| value.trim().parse::<u16>().ok())
        .filter(|port| *port >= 1024)
        .unwrap_or(DEFAULT_PORT)
}

/// The health endpoint URL for a given port.
#[must_use]
pub fn health_url(port: u16) -> String {
    format!("http://{LOOPBACK_HOST}:{port}/healthz")
}

/// The compose file to start: the environment override, else the repository's.
///
/// Only an existing file is returned. Until M10 publishes images, compose
/// builds them from the repository, so a packaged app without a checkout has
/// nothing it could start -- and reports that rather than a docker error.
#[must_use]
pub fn locate_compose_file(env_value: Option<&str>, repo_root: Option<&Path>) -> Option<PathBuf> {
    if let Some(raw) = env_value.map(str::trim).filter(|raw| !raw.is_empty()) {
        let path = PathBuf::from(raw);
        return path.is_file().then_some(path);
    }
    repo_root
        .map(|root| root.join("compose.yaml"))
        .filter(|path| path.is_file())
}

/// Whether an HTTP status line reports success.
#[must_use]
pub fn is_ok_status_line(response: &[u8]) -> bool {
    let line = response.split(|byte| *byte == b'\n').next().unwrap_or(&[]);
    line.starts_with(b"HTTP/1.") && line.windows(5).any(|window| window == b" 200 ")
}

/// Whether the backend answers `/healthz` on loopback.
///
/// Plain `std::net` rather than an HTTP client crate: one GET to a fixed
/// loopback address does not justify a dependency (spec rule 5).
#[must_use]
pub fn backend_is_up(port: u16, timeout: Duration) -> bool {
    let address = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut stream) = TcpStream::connect_timeout(&address, timeout) else {
        return false;
    };
    if stream.set_read_timeout(Some(timeout)).is_err()
        || stream.set_write_timeout(Some(timeout)).is_err()
    {
        return false;
    }
    let request = format!("GET /healthz HTTP/1.0\r\nHost: {LOOPBACK_HOST}\r\n\r\n");
    if stream.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut head = [0_u8; 32];
    let mut filled = 0;
    while filled < head.len() {
        match stream.read(&mut head[filled..]) {
            Ok(0) | Err(_) => break,
            Ok(read) => filled += read,
        }
    }
    is_ok_status_line(&head[..filled])
}

/// The last few lines of docker's stderr, which is where it explains itself.
fn tail(bytes: &[u8]) -> String {
    let text = String::from_utf8_lossy(bytes);
    let lines: Vec<&str> = text
        .lines()
        .filter(|line| !line.trim().is_empty())
        .collect();
    let start = lines.len().saturating_sub(5);
    lines[start..].join("\n")
}

/// Make sure the backend is up, starting the compose stack if it is not.
///
/// Blocking: a first `compose up` builds images. Call it off the main thread.
/// `report` is told when starting begins, so the UI can say "starting" rather
/// than "unreachable" while it waits.
#[must_use]
pub fn ensure_backend(port: u16, compose_file: Option<&Path>, report: impl Fn(Startup)) -> Startup {
    if backend_is_up(port, Duration::from_secs(1)) {
        return Startup::AlreadyRunning;
    }
    let Some(file) = compose_file else {
        return Startup::NoComposeFile;
    };
    let info = daemon_info().run().map(|output| output.status.success());
    if let Some(problem) = classify_daemon(&info) {
        return problem;
    }
    report(Startup::Starting);
    match compose_up(file, port).run() {
        Ok(output) if output.status.success() => Startup::Started,
        Ok(output) => Startup::Failed(tail(&output.stderr)),
        Err(error) => Startup::Failed(error.to_string()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolve_port_defaults_when_unset() {
        assert_eq!(resolve_port(None), DEFAULT_PORT);
    }

    #[test]
    fn resolve_port_reads_a_valid_value() {
        assert_eq!(resolve_port(Some("  9123 ")), 9123);
    }

    #[test]
    fn resolve_port_falls_back_on_garbage() {
        for raw in ["", "  ", "abc", "80.5", "-1", "99999", "8756;rm -rf /"] {
            assert_eq!(resolve_port(Some(raw)), DEFAULT_PORT, "input: {raw:?}");
        }
    }

    #[test]
    fn resolve_port_rejects_privileged_ports() {
        for raw in ["0", "1", "80", "443", "1023"] {
            assert_eq!(resolve_port(Some(raw)), DEFAULT_PORT, "input: {raw:?}");
        }
        assert_eq!(resolve_port(Some("1024")), 1024);
    }

    #[test]
    fn health_url_is_loopback() {
        assert_eq!(health_url(8756), "http://127.0.0.1:8756/healthz");
    }

    #[test]
    fn status_lines_are_read_strictly() {
        assert!(is_ok_status_line(b"HTTP/1.1 200 OK\r\n"));
        assert!(is_ok_status_line(b"HTTP/1.0 200 OK\r\nserver: x"));
        assert!(!is_ok_status_line(b"HTTP/1.1 500 Internal\r\n"));
        assert!(!is_ok_status_line(b"HTTP/1.1 404 Not Found\r\n"));
        assert!(!is_ok_status_line(b"garbage 200 here"));
        assert!(!is_ok_status_line(b""));
    }

    #[test]
    fn nothing_listening_is_not_up() {
        let port = std::net::TcpListener::bind("127.0.0.1:0")
            .and_then(|listener| listener.local_addr())
            .map(|address| address.port())
            .expect("a free port");
        assert!(!backend_is_up(port, Duration::from_millis(500)));
    }

    #[test]
    fn a_server_answering_200_is_up() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("bind");
        let port = listener.local_addr().expect("address").port();
        let server = std::thread::spawn(move || {
            if let Ok((mut stream, _)) = listener.accept() {
                let mut request = [0_u8; 256];
                let _ = stream.read(&mut request);
                let _ = stream.write_all(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\n{}");
            }
        });
        assert!(backend_is_up(port, Duration::from_secs(2)));
        server.join().expect("server thread");
    }

    #[test]
    fn the_compose_file_override_wins_and_must_exist() {
        let unique = format!("voxforge-compose-{}", std::process::id());
        let dir = std::env::temp_dir().join(unique);
        std::fs::create_dir_all(&dir).expect("temp dir");
        let file = dir.join("compose.yaml");
        std::fs::write(&file, "services: {}\n").expect("write");

        let env = file.to_string_lossy().into_owned();
        assert_eq!(locate_compose_file(Some(&env), None), Some(file.clone()));
        assert_eq!(locate_compose_file(None, Some(&dir)), Some(file.clone()));
        let missing = dir.join("nope.yaml").to_string_lossy().into_owned();
        assert_eq!(locate_compose_file(Some(&missing), Some(&dir)), None);
        assert_eq!(locate_compose_file(Some("  "), Some(&dir)), Some(file));

        std::fs::remove_dir_all(&dir).expect("cleanup");
    }

    #[test]
    fn no_compose_file_is_reported_before_docker_is_consulted() {
        // A port nothing listens on, and no file: the answer must be "no
        // compose file", not a docker error from trying anyway.
        let port = std::net::TcpListener::bind("127.0.0.1:0")
            .and_then(|listener| listener.local_addr())
            .map(|address| address.port())
            .expect("a free port");
        assert_eq!(ensure_backend(port, None, |_| {}), Startup::NoComposeFile);
    }

    #[test]
    fn startup_serialises_for_the_ui() {
        let json = serde_json::to_string(&Startup::DockerMissing).expect("serialise");
        assert_eq!(json, r#"{"state":"docker-missing"}"#);
        let failed = Startup::Failed("boom".to_owned());
        let json = serde_json::to_string(&failed).expect("serialise");
        assert_eq!(json, r#"{"state":"failed","detail":"boom"}"#);
    }
}
