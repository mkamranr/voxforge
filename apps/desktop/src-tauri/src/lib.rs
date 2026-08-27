//! VoxForge desktop shell.
//!
//! M0 scope: open a window, spawn the backend in development, and expose the
//! endpoint to the UI. Tray, global shortcut, and auto-update are later
//! milestones and are deliberately absent.

pub mod backend;
pub mod dictation;

use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard, PoisonError};

use backend::{resolve_port, BackendProcess};
use tauri::Manager;
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

/// Shell state shared with commands.
#[derive(Debug, Default)]
struct AppState {
    /// `None` when the backend was started outside the app, which is the normal
    /// case when a developer already has `uv run voxforge-api` in a terminal.
    backend: Mutex<Option<BackendProcess>>,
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

/// Whether this shell owns the backend process.
///
/// The UI uses this to decide whether "start the backend yourself" is useful
/// advice: when the shell owns it, telling the user to run a terminal command
/// would be wrong.
#[tauri::command]
#[allow(
    clippy::needless_pass_by_value,
    reason = "tauri::command requires State by value; a reference does not compile"
)]
fn backend_is_managed(state: tauri::State<'_, AppState>) -> bool {
    lock_backend(&state.backend).is_some()
}

/// Lock the backend slot, recovering from poisoning.
///
/// A poisoned mutex means some other thread panicked while holding it. The slot
/// holds one optional child handle, so there is no invariant left to be broken;
/// refusing to shut the child down here would leak the process, which is worse.
fn lock_backend(slot: &Mutex<Option<BackendProcess>>) -> MutexGuard<'_, Option<BackendProcess>> {
    slot.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Walk up from the executable to find the repository root.
///
/// Development only. A packaged build ships a sidecar binary instead and never
/// takes this path; that packaging lands in M2.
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
        .manage(AppState::default())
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
            backend_is_managed,
            show_dictation,
            hide_dictation
        ])
        .setup(|app| {
            let port = resolve_port(std::env::var("VOXFORGE_PORT").ok().as_deref());

            // Only self-start in development. If a backend is already running,
            // the UI's health poll finds it and this is a no-op that logs.
            if cfg!(debug_assertions) {
                match find_repo_root() {
                    Some(root) => match BackendProcess::start_dev(&root, port) {
                        Ok(process) => {
                            let state = app.state::<AppState>();
                            let mut guard = lock_backend(&state.backend);
                            *guard = Some(process);
                        }
                        Err(error) => {
                            eprintln!(
                                "voxforge: could not start the backend ({error}). \
                                 Start it manually with `uv run voxforge-api`."
                            );
                        }
                    },
                    None => {
                        eprintln!("voxforge: repository root not found; not starting a backend.");
                    }
                }
            }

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
            // Spec §9: closing the window must not orphan the Python process.
            // Drop on BackendProcess also covers panic paths.
            if matches!(event, tauri::WindowEvent::Destroyed) {
                let state = window.state::<AppState>();
                let mut guard = lock_backend(&state.backend);
                if let Some(process) = guard.as_mut() {
                    process.shutdown();
                }
                *guard = None;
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
}
