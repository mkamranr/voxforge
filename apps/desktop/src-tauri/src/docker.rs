//! The docker invocations the shell makes (ADR-018).
//!
//! Spec §7: subprocess arguments are never shell-interpolated. Every docker
//! invocation is an argv vector handed straight to `Command`, so a compose
//! file path containing a space, a quote, or a semicolon is inert.

use std::io::ErrorKind;
use std::path::Path;
use std::process::{Command, Output, Stdio};

use crate::backend::Startup;

/// The compose project the shell starts, so `docker compose ps` finds it.
pub const COMPOSE_PROJECT: &str = "voxforge";

/// One docker invocation: an argv vector and environment overrides.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Invocation {
    /// Executable name, resolved through `PATH`.
    pub program: String,
    /// Arguments, already split. Never a shell string.
    pub args: Vec<String>,
    /// Environment overrides, as key/value pairs.
    pub env: Vec<(String, String)>,
}

impl Invocation {
    /// The same invocation with these environment overrides added.
    #[must_use]
    pub fn with_envs(mut self, env: &[(String, String)]) -> Self {
        self.env.extend_from_slice(env);
        self
    }

    /// Run to completion, capturing output.
    ///
    /// # Errors
    ///
    /// Returns the I/O error if `docker` cannot be started -- `NotFound` when
    /// it is not installed.
    pub fn run(&self) -> std::io::Result<Output> {
        let mut command = Command::new(&self.program);
        command
            .args(&self.args)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        for (key, value) in &self.env {
            command.env(key, value);
        }
        command.output()
    }
}

fn compose(compose_file: &Path, port: u16, action: &[&str]) -> Invocation {
    let mut args = vec![
        "compose".to_owned(),
        "--file".to_owned(),
        compose_file.to_string_lossy().into_owned(),
        "--project-name".to_owned(),
        COMPOSE_PROJECT.to_owned(),
    ];
    args.extend(action.iter().map(|part| (*part).to_owned()));
    Invocation {
        program: "docker".to_owned(),
        args,
        env: vec![("VOXFORGE_PORT".to_owned(), port.to_string())],
    }
}

/// `docker compose up --detach` for the given file and port.
#[must_use]
pub fn compose_up(compose_file: &Path, port: u16) -> Invocation {
    compose(compose_file, port, &["up", "--detach"])
}

/// `docker compose stop`: containers stop, the data volume is untouched.
#[must_use]
pub fn compose_stop(compose_file: &Path, port: u16) -> Invocation {
    compose(compose_file, port, &["stop"])
}

/// `docker info`, which fails when the daemon is not running.
#[must_use]
pub fn daemon_info() -> Invocation {
    Invocation {
        program: "docker".to_owned(),
        args: vec![
            "info".to_owned(),
            "--format".to_owned(),
            "{{.ServerVersion}}".to_owned(),
        ],
        env: Vec::new(),
    }
}

/// Turn the outcome of `docker info` into a problem, or `None` if Docker is ready.
#[must_use]
pub fn classify_daemon(outcome: &std::io::Result<bool>) -> Option<Startup> {
    match outcome {
        Ok(true) => None,
        Ok(false) => Some(Startup::DockerStopped),
        Err(error) if error.kind() == ErrorKind::NotFound => Some(Startup::DockerMissing),
        Err(error) => Some(Startup::Failed(error.to_string())),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn assert_no_shell_syntax(command: &Invocation) {
        for arg in std::iter::once(&command.program).chain(command.args.iter()) {
            for forbidden in [';', '|', '&', '$', '`', '>', '<'] {
                assert!(!arg.contains(forbidden), "{forbidden:?} in {arg:?}");
            }
        }
    }

    #[test]
    fn compose_commands_are_argv_vectors_not_shell_strings() {
        let file = Path::new("/repo/compose.yaml");
        let commands = [
            compose_up(file, 8756),
            compose_stop(file, 8756),
            daemon_info(),
        ];
        for command in commands {
            assert_eq!(command.program, "docker");
            assert_no_shell_syntax(&command);
        }
    }

    #[test]
    fn compose_up_names_the_file_project_and_detaches() {
        let command = compose_up(Path::new("/repo/compose.yaml"), 9123);
        assert_eq!(
            command.args,
            [
                "compose",
                "--file",
                "/repo/compose.yaml",
                "--project-name",
                COMPOSE_PROJECT,
                "up",
                "--detach"
            ]
        );
        assert!(command
            .env
            .contains(&("VOXFORGE_PORT".to_owned(), "9123".to_owned())));
    }

    #[test]
    fn added_overrides_keep_the_port() {
        let media = [("VOXFORGE_MEDIA_DIR".to_owned(), "/m".to_owned())];
        let file = Path::new("/r/compose.yaml");
        let command = compose_up(file, 9123).with_envs(&media);
        let port = ("VOXFORGE_PORT".to_owned(), "9123".to_owned());
        assert_eq!(command.env, [port, media[0].clone()]);
    }

    #[test]
    fn compose_stop_never_removes_the_data_volume() {
        let command = compose_stop(Path::new("/repo/compose.yaml"), 8756);
        assert_eq!(command.args.last().map(String::as_str), Some("stop"));
        assert!(!command.args.iter().any(|arg| arg == "down" || arg == "-v"));
    }

    #[test]
    fn a_hostile_compose_path_is_passed_verbatim_as_one_argument() {
        let nasty = Path::new("/tmp/a b; rm -rf $HOME/'quote\"/compose.yaml");
        let command = compose_up(nasty, 8756);
        assert_eq!(command.args[2], nasty.to_string_lossy());
    }

    #[test]
    fn a_missing_docker_is_reported_as_missing() {
        let outcome: std::io::Result<bool> = Err(std::io::Error::from(ErrorKind::NotFound));
        assert_eq!(classify_daemon(&outcome), Some(Startup::DockerMissing));
    }

    #[test]
    fn a_stopped_daemon_is_reported_as_stopped() {
        assert_eq!(classify_daemon(&Ok(false)), Some(Startup::DockerStopped));
        assert_eq!(classify_daemon(&Ok(true)), None);
    }

    #[test]
    fn spawning_a_missing_executable_is_an_error_not_a_panic() {
        let command = Invocation {
            program: "voxforge-definitely-not-a-real-binary".to_owned(),
            args: vec![],
            env: vec![],
        };
        let outcome = command.run().map(|output| output.status.success());
        assert_eq!(classify_daemon(&outcome), Some(Startup::DockerMissing));
    }
}
