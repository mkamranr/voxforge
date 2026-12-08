//! VoxForge desktop shell.
//!
//! Opens the window, registers the dictation shortcut, and makes sure the
//! backend is reachable. Since M5 the backend is a Docker compose stack
//! (ADR-018): the shell starts it if it is down and reports precisely why when
//! it cannot, but it no longer owns a Python process. Tray and auto-update are
//! later milestones and are deliberately absent.

pub mod backend;
pub mod dictation;
pub mod docker;

use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard, PoisonError};

use backend::{resolve_port, Startup};
use tauri::Manager;
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

/// Shell state shared with commands.
#[derive(Debug)]
struct AppState {
    /// What the shell knows about the backend. Read by the UI, so "unreachable"
    /// can say *why*: Docker missing, Docker stopped, or still starting.
    startup: Mutex<Startup>,
    /// The compose file the shell would start, if one was found.
    compose_file: Option<PathBuf>,
    /// Environment the shell adds to its compose invocations.
    compose_env: Vec<(String, String)>,
}

impl AppState {
    /// Find the compose file, and what starting it needs (ADR-018).
    fn new(app: &tauri::App) -> Self {
        let resources = app.path().resource_dir().ok();
        let bundled = resources.map(|dir| dir.join("compose.yaml"));
        let checkout = find_repo_root().map(|root| root.join("compose.yaml"));
        let debug = cfg!(debug_assertions);
        let candidates = backend::compose_candidates(bundled.clone(), checkout, debug);
        let overridden = std::env::var(backend::COMPOSE_FILE_ENV).ok();
        let compose_file = backend::locate_compose_file(overridden.as_deref(), &candidates);

        // The bundled file's media folder would default to the install
        // directory, which may be read-only; use the shell's own instead.
        let mut compose_env = Vec::new();
        let starts_bundled = compose_file.is_some() && compose_file == bundled;
        if starts_bundled && std::env::var_os(backend::MEDIA_DIR_ENV).is_none() {
            if let Some(media) = media_dir(app) {
                let media = media.to_string_lossy().into_owned();
                compose_env.push((backend::MEDIA_DIR_ENV.to_owned(), media));
            }
        }

        Self {
            startup: Mutex::new(Startup::NotChecked),
            compose_file,
            compose_env,
        }
    }
}

/// The shell's own folder for media to transcribe, created if need be.
fn media_dir(app: &tauri::App) -> Option<PathBuf> {
    let media = app.path().app_local_data_dir().ok()?.join("media");
    if let Err(error) = std::fs::create_dir_all(&media) {
        eprintln!("voxforge: could not create {} ({error})", media.display());
        return None;
    }
    Some(media)
}

/// The port the UI should talk to.
#[tauri::command]
fn backend_port() -> u16 {
    resolve_port(std::env::var("VOXFORGE_PORT").ok().as_deref())
}

/// Show the dictation overlay from the UI.
#[tauri::command]
#[allow(
    clippy::needless_pass_by_value,
    reason = "tauri::command requires AppHandle by value"
)]
fn show_dictation(app: tauri::AppHandle) -> Result<(), String> {
    dictation::show_overlay(&app).map_err(|error| error.to_string())
}

/// Hide the dictation overlay from the UI.
#[tauri::command]
#[allow(
    clippy::needless_pass_by_value,
    reason = "tauri::command requires AppHandle by value"
)]
fn hide_dictation(app: tauri::AppHandle) -> Result<(), String> {
    dictation::hide_overlay(&app).map_err(|error| error.to_string())
}

/// What the shell knows about the backend: starting, started, or why not.
#[tauri::command]
#[allow(
    clippy::needless_pass_by_value,
    reason = "tauri::command requires State by value; a reference does not compile"
)]
fn backend_startup(state: tauri::State<'_, AppState>) -> Startup {
    lock(&state.startup).clone()
}

/// Lock a mutex, recovering from poisoning.
///
/// A poisoned mutex means some other thread panicked while holding it. These
/// hold plain values with no invariant to break, and refusing to read them
/// would leave the UI with no explanation at all.
fn lock<T>(slot: &Mutex<T>) -> MutexGuard<'_, T> {
    slot.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Walk up from the working directory to find the repository root.
///
/// Its `compose.yaml` builds the images from source: what a debug build
/// starts, and what a packaged app falls back to without a bundled file.
fn find_repo_root() -> Option<PathBuf> {
    let mut dir = std::env::current_dir().ok()?;
    loop {
        if dir.join("pnpm-workspace.yaml").is_file() && dir.join("uv.lock").is_file() {
            return Some(dir);
        }
        if !dir.pop() {
            return None;
        }
    }
}

/// Build and run the application.
///
/// # Panics
///
/// Panics if Tauri cannot initialise, which is unrecoverable.
pub fn run() {
    tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _shortcut, event| {
                    // Only on press. Without this the overlay toggles twice
                    // per keypress and appears not to open at all.
                    if event.state() == ShortcutState::Pressed {
                        if let Err(error) = dictation::toggle_overlay(app) {
                            eprintln!("voxforge: could not toggle the overlay: {error}");
                        }
                    }
                })
                .build(),
        )
        .invoke_handler(tauri::generate_handler![
            backend_port,
            backend_startup,
            show_dictation,
            hide_dictation
        ])
        .setup(|app| {
            app.manage(AppState::new(app));
            let port = resolve_port(std::env::var("VOXFORGE_PORT").ok().as_deref());

            // Off the main thread: a first `compose up` builds images, which
            // takes minutes, and the window must open and explain meanwhile.
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                let state = handle.state::<AppState>();
                let compose_file = state.compose_file.as_deref();
                let env = &state.compose_env;
                let outcome = backend::ensure_backend(port, compose_file, env, |progress| {
                    *lock(&state.startup) = progress;
                });
                if let Startup::Failed(reason) = &outcome {
                    eprintln!("voxforge: could not start the backend: {reason}");
                }
                *lock(&state.startup) = outcome;
            });

            // Registered leniently. Any global shortcut collides with
            // something on somebody's machine, and a hotkey clash must not
            // stop the application starting -- so a failure is reported and
            // the rest of the app carries on. ADR-013 notes this needs no
            // Accessibility permission; that requirement belongs to keystroke
            // injection, which this deliberately does not do.
            let shortcut = Shortcut::new(Some(Modifiers::SHIFT | Modifiers::SUPER), Code::KeyD);
            if let Err(error) = app.global_shortcut().register(shortcut) {
                eprintln!(
                    "voxforge: could not register {} ({error}). \
                     Dictation is still available from the Transcribe screen.",
                    dictation::DEFAULT_SHORTCUT
                );
            }

            Ok(())
        })
        .on_window_event(|window, event| {
            // The stack outlives the window by default: the CLI and a browser
            // may be using it too. Stopping it is opt-in, applies only to a
            // stack this shell started, and only when the main window -- not
            // the dictation overlay -- goes away.
            if !matches!(event, tauri::WindowEvent::Destroyed) || window.label() != "main" {
                return;
            }
            if std::env::var(backend::STOP_ON_QUIT_ENV).ok().as_deref() != Some("1") {
                return;
            }
            let state = window.state::<AppState>();
            let started = matches!(*lock(&state.startup), Startup::Started);
            if let (true, Some(file)) = (started, state.compose_file.as_deref()) {
                let port = resolve_port(std::env::var("VOXFORGE_PORT").ok().as_deref());
                let env = &state.compose_env;
                if let Err(error) = backend::compose_stop(file, port).with_envs(env).run() {
                    eprintln!("voxforge: could not stop the backend: {error}");
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("failed to start the VoxForge shell");
}

#[cfg(test)]
mod tests {
    use super::*;
    use backend::DEFAULT_PORT;

    #[test]
    fn backend_port_defaults_when_the_environment_is_unset() {
        // Reads the ambient environment, so only assert the fallback is sane.
        let port = resolve_port(None);
        assert_eq!(port, DEFAULT_PORT);
    }

    #[test]
    fn find_repo_root_locates_the_workspace_from_within_it() {
        // The test binary runs inside the repository, so both marker files
        // must be discoverable by walking upwards.
        let root = find_repo_root().expect("repository root should be found");
        assert!(root.join("pnpm-workspace.yaml").is_file());
        assert!(root.join("uv.lock").is_file());
    }

    #[test]
    fn find_repo_root_requires_both_markers() {
        // Guards against matching some unrelated ancestor that happens to hold
        // one of the two files.
        let root = find_repo_root().expect("repository root should be found");
        assert!(root.join("Cargo.toml").is_file());
    }

    #[test]
    fn the_repository_compose_file_is_what_the_shell_starts() {
        // ADR-018: a debug build with no override starts the stack defined
        // at the repository root, even when a bundled file exists.
        let root = find_repo_root().expect("repository root should be found");
        let bundled = root.join("apps/desktop/src-tauri/resources/compose.yaml");
        let checkout = root.join("compose.yaml");
        let candidates = backend::compose_candidates(Some(bundled), Some(checkout), true);
        let found = backend::locate_compose_file(None, &candidates);
        assert_eq!(found, Some(root.join("compose.yaml")));
    }
}
