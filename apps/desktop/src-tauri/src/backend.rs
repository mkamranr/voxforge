//! Supervision of the Python backend child process.
//!
//! Spec §7: subprocess arguments are never shell-interpolated. Everything here
//! builds an argv vector handed straight to `Command`, so a data directory
//! containing a space, a quote, or a semicolon is inert.
//!
//! M0 scope: development launch via `uv run`. Packaging a standalone sidecar
//! binary for release builds is M2 work, gated behind the model manager landing.

use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};

/// Default loopback port. Must match `voxforge_core.config.DEFAULT_PORT`.
pub const DEFAULT_PORT: u16 = 8756;

/// The only address the backend is ever reachable on (spec §7).
pub const LOOPBACK_HOST: &str = "127.0.0.1";

/// Opt the backend into exiting when our end of its stdin closes.
///
/// See `voxforge_api.parent_watch`. This is what makes the no-orphan guarantee
/// hold even when this process is killed by a signal that runs no destructors.
pub const EXIT_ON_PARENT_EOF: &str = "VOXFORGE_EXIT_ON_PARENT_EOF";

/// How the backend should be started.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BackendCommand {
    /// Executable name, resolved through `PATH`.
    pub program: String,
    /// Arguments, already split. Never a shell string.
    pub args: Vec<String>,
    /// Directory to run in.
    pub working_dir: PathBuf,
    /// Environment overrides, as key/value pairs.
    pub env: Vec<(String, String)>,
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

/// Path to the backend executable inside the app-owned virtualenv.
///
/// Deliberately *not* `uv run voxforge-api`. `uv run` execs the interpreter as
/// its own child, which would make Python our grandchild -- and killing `uv`
/// then leaves Python running. Spec section 9 requires that closing the window
/// orphans nothing, so the interpreter must be our direct child.
#[must_use]
pub fn venv_backend_path(repo_root: &Path) -> PathBuf {
    let venv = repo_root.join(".venv");
    if cfg!(windows) {
        venv.join("Scripts").join("voxforge-api.exe")
    } else {
        venv.join("bin").join("voxforge-api")
    }
}

/// Build the development launch command for an already-resolved executable.
///
/// Returns an argv vector, never a shell string, so no user-controlled value
/// can be interpreted as shell syntax.
#[must_use]
pub fn dev_command(program: &Path, repo_root: &Path, port: u16) -> BackendCommand {
    BackendCommand {
        program: program.to_string_lossy().into_owned(),
        args: Vec::new(),
        working_dir: repo_root.to_path_buf(),
        env: vec![
            ("VOXFORGE_PORT".to_owned(), port.to_string()),
            (EXIT_ON_PARENT_EOF.to_owned(), "1".to_owned()),
        ],
    }
}

impl BackendCommand {
    /// Spawn the process.
    ///
    /// # Errors
    ///
    /// Returns the underlying I/O error if the executable is missing or cannot
    /// be started -- most commonly `uv` not being on `PATH`.
    pub fn spawn(&self) -> std::io::Result<Child> {
        let mut command = Command::new(&self.program);
        command
            .args(&self.args)
            .current_dir(&self.working_dir)
            // Piped, not null: we hold the write end open for the lifetime of
            // this process. When we die -- however we die -- the kernel closes
            // it and the backend sees EOF and exits. See EXIT_ON_PARENT_EOF.
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        for (key, value) in &self.env {
            command.env(key, value);
        }

        command.spawn()
    }
}

/// A spawned backend, killed when dropped.
///
/// Spec §9 requires that closing the window leaves no orphaned Python process.
/// That is enforced twice over, because `Drop` alone is not enough: a signal
/// terminates this process without running any destructor.
///
/// 1. `Drop` kills the child on the clean shutdown and panic paths.
/// 2. The child holds the read end of a pipe whose write end lives exactly as
///    long as this process. However this process dies, the kernel closes that
///    pipe, and the backend exits on EOF. This is the actual guarantee.
#[derive(Debug)]
pub struct BackendProcess {
    child: Child,
    port: u16,
    /// Held, never written to. Dropping it closes the pipe, which is the signal
    /// the backend watches for. Kept as a field precisely so it is not dropped
    /// early.
    _parent_pipe: Option<ChildStdin>,
}

impl BackendProcess {
    /// Start the backend for development.
    ///
    /// # Errors
    ///
    /// Returns `NotFound` when the virtualenv has not been created yet, with a
    /// message naming the bootstrap script, and propagates any spawn failure.
    pub fn start_dev(repo_root: &Path, port: u16) -> std::io::Result<Self> {
        let program = venv_backend_path(repo_root);
        if !program.is_file() {
            return Err(std::io::Error::new(
                std::io::ErrorKind::NotFound,
                format!(
                    "backend executable not found at {}. Run `bash scripts/bootstrap.sh`.",
                    program.display()
                ),
            ));
        }

        let mut child = dev_command(&program, repo_root, port).spawn()?;
        let parent_pipe = child.stdin.take();
        Ok(Self {
            child,
            port,
            _parent_pipe: parent_pipe,
        })
    }

    #[must_use]
    pub const fn port(&self) -> u16 {
        self.port
    }

    /// Whether the child is still running.
    ///
    /// # Errors
    ///
    /// Propagates errors from waiting on the child.
    pub fn is_running(&mut self) -> std::io::Result<bool> {
        Ok(self.child.try_wait()?.is_none())
    }

    /// Terminate the child and reap it.
    ///
    /// Idempotent: killing an already-exited process is not an error.
    ///
    /// This kills our direct child only. That is sufficient today because the
    /// backend spawns nothing itself. From M2, when engines run in their own
    /// subprocesses, this must become a process-group kill or those engines
    /// will survive shutdown.
    ///
    /// Note that this is the *fast* path, not the guarantee. If this process is
    /// killed by a signal, no destructor runs and this is never called -- the
    /// stdin pipe closing is what actually stops the backend then.
    pub fn shutdown(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Drop for BackendProcess {
    fn drop(&mut self) {
        self.shutdown();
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
        assert_eq!(resolve_port(Some("9123")), 9123);
    }

    #[test]
    fn resolve_port_tolerates_surrounding_whitespace() {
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
        // Matches the backend's own validation: never require elevation.
        for raw in ["0", "1", "80", "443", "1023"] {
            assert_eq!(resolve_port(Some(raw)), DEFAULT_PORT, "input: {raw:?}");
        }
        assert_eq!(resolve_port(Some("1024")), 1024);
    }

    #[test]
    fn health_url_is_loopback() {
        assert_eq!(health_url(8756), "http://127.0.0.1:8756/healthz");
        assert!(health_url(1024).starts_with("http://127.0.0.1:"));
    }

    #[test]
    fn dev_command_uses_an_argv_vector_not_a_shell_string() {
        let program = venv_backend_path(Path::new("/repo"));
        let command = dev_command(&program, Path::new("/repo"), 8756);

        // No element may smuggle in shell syntax or extra words.
        for arg in std::iter::once(&command.program).chain(command.args.iter()) {
            assert!(!arg.contains(';'), "shell metacharacter in {arg:?}");
            assert!(!arg.contains('|'));
            assert!(!arg.contains('&'));
            assert!(!arg.contains('$'));
            assert!(!arg.contains('`'));
        }
    }

    #[test]
    fn backend_is_spawned_directly_not_through_uv_run() {
        // Regression test for an orphaned-process bug found in M0 verification.
        // `uv run voxforge-api` execs Python as uv's own child, so Python was
        // our grandchild and killing uv left it running -- which spec section 9
        // forbids. The interpreter must be our direct child.
        let program = venv_backend_path(Path::new("/repo"));
        let command = dev_command(&program, Path::new("/repo"), 8756);

        assert_ne!(command.program, "uv");
        assert!(!command.args.contains(&"run".to_owned()));
        assert!(command.args.is_empty(), "no wrapper arguments expected");
        assert!(command.program.contains(".venv"));
    }

    #[test]
    fn venv_backend_path_points_inside_the_app_owned_venv() {
        let path = venv_backend_path(Path::new("/repo"));
        assert!(path.starts_with("/repo/.venv"));
        assert!(path.ends_with(if cfg!(windows) {
            "voxforge-api.exe"
        } else {
            "voxforge-api"
        }));
    }

    #[test]
    fn dev_command_opts_the_backend_into_parent_death_detection() {
        // Regression test for an orphaned-process bug found in M0 verification.
        // Killing the shell with SIGTERM runs no Rust destructor, so Drop never
        // fired and the backend survived. The pipe does not depend on us
        // running any code at exit.
        let program = venv_backend_path(Path::new("/repo"));
        let command = dev_command(&program, Path::new("/repo"), 8756);
        assert!(command
            .env
            .contains(&(EXIT_ON_PARENT_EOF.to_owned(), "1".to_owned())));
    }

    #[test]
    fn dev_command_passes_the_port_through_the_environment() {
        let program = venv_backend_path(Path::new("/repo"));
        let command = dev_command(&program, Path::new("/repo"), 9123);
        assert!(command
            .env
            .contains(&("VOXFORGE_PORT".to_owned(), "9123".to_owned())));
    }

    #[test]
    fn dev_command_preserves_a_hostile_working_directory_verbatim() {
        // A path like this would be catastrophic through a shell and is inert
        // through an argv vector. It must survive unchanged, not be escaped.
        let nasty = Path::new("/tmp/a b; rm -rf $HOME/'quote\"");
        let program = venv_backend_path(nasty);
        let command = dev_command(&program, nasty, 8756);
        assert_eq!(command.working_dir, nasty);
    }

    #[test]
    fn dev_command_runs_in_the_repository_root() {
        let program = venv_backend_path(Path::new("/repo/root"));
        let command = dev_command(&program, Path::new("/repo/root"), 8756);
        assert_eq!(command.working_dir, PathBuf::from("/repo/root"));
    }

    #[test]
    fn start_dev_reports_a_missing_venv_with_actionable_advice() {
        let error = BackendProcess::start_dev(Path::new("/nonexistent-repo"), 8756)
            .expect_err("a missing venv must be an error");
        assert_eq!(error.kind(), std::io::ErrorKind::NotFound);
        assert!(error.to_string().contains("bootstrap.sh"));
    }

    #[test]
    fn spawning_a_missing_executable_is_an_error_not_a_panic() {
        let command = BackendCommand {
            program: "voxforge-definitely-not-a-real-binary".to_owned(),
            args: vec![],
            working_dir: std::env::temp_dir(),
            env: vec![],
        };
        assert!(command.spawn().is_err());
    }
}
