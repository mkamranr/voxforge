//! The dictation overlay: a global shortcut and a small always-on-top window.
//!
//! ADR-013 chose overlay-and-clipboard over keystroke injection, so this module
//! contains no code that synthesises input into other applications. It opens a
//! window, and that is the whole of its privilege.
//!
//! The shortcut itself needs no Accessibility permission on any platform --
//! that requirement belongs to injection, not to hotkeys, which is much of why
//! the trade in ADR-013 is worth making.

use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder};

/// Label of the overlay window. Also its identity for show/hide.
pub const OVERLAY_LABEL: &str = "dictation";

/// Route the overlay loads. Hash routing, per the M1 decision.
const OVERLAY_ROUTE: &str = "index.html#/dictate";

/// Default shortcut.
///
/// Cmd/Ctrl+Shift+D avoids the single-modifier combinations applications
/// commonly own, and D is mnemonic. It is a default rather than a fixed
/// binding: any global shortcut will collide with something on somebody's
/// machine, so it is registered leniently and a failure is reported rather
/// than fatal.
pub const DEFAULT_SHORTCUT: &str = "CmdOrCtrl+Shift+D";

/// Overlay dimensions. Deliberately small: it exists to show a few lines of
/// text over whatever the user is working in, not to be a second main window.
const OVERLAY_WIDTH: f64 = 460.0;
const OVERLAY_HEIGHT: f64 = 260.0;

// Checked at compile time rather than in a test. A test comparing two
// constants is a tautology the compiler can fold away -- clippy says so -- and
// a const assertion catches the same mistake earlier and without being run.
const _: () = assert!(
    OVERLAY_WIDTH < 700.0 && OVERLAY_HEIGHT < 400.0,
    "the overlay sits over the user's actual work; at this size it would be a \
     second main window"
);

/// Show the overlay, creating it on first use.
///
/// # Errors
///
/// Returns the Tauri error if the window cannot be created or focused.
pub fn show_overlay(app: &AppHandle) -> tauri::Result<()> {
    if let Some(window) = app.get_webview_window(OVERLAY_LABEL) {
        window.show()?;
        window.set_focus()?;
        return Ok(());
    }

    WebviewWindowBuilder::new(app, OVERLAY_LABEL, WebviewUrl::App(OVERLAY_ROUTE.into()))
        .title("VoxForge dictation")
        .inner_size(OVERLAY_WIDTH, OVERLAY_HEIGHT)
        .resizable(false)
        // Above other windows, because the point is to see it while working in
        // something else.
        .always_on_top(true)
        // No entry in the dock or task switcher: this is a transient panel, and
        // an overlay that accumulates in the switcher is clutter.
        .skip_taskbar(true)
        .focused(true)
        .build()?;

    Ok(())
}

/// Hide the overlay if it exists.
///
/// Hidden rather than destroyed, so reopening is instant and any in-flight
/// dictation state in the web view survives a stray keypress.
///
/// # Errors
///
/// Returns the Tauri error if the window cannot be hidden.
pub fn hide_overlay(app: &AppHandle) -> tauri::Result<()> {
    if let Some(window) = app.get_webview_window(OVERLAY_LABEL) {
        window.hide()?;
    }
    Ok(())
}

/// Show the overlay if hidden, hide it if visible.
///
/// # Errors
///
/// Returns the Tauri error if window state cannot be read or changed.
pub fn toggle_overlay(app: &AppHandle) -> tauri::Result<()> {
    match app.get_webview_window(OVERLAY_LABEL) {
        Some(window) if window.is_visible().unwrap_or(false) => {
            window.hide()?;
            Ok(())
        }
        _ => show_overlay(app),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_overlay_route_uses_hash_routing() {
        // A packaged build serves from a custom protocol with no server to
        // rewrite unknown paths, so a history-router URL would 404 in the
        // desktop app while working in the dev server.
        assert!(OVERLAY_ROUTE.contains("#/"));
    }

    #[test]
    fn the_default_shortcut_carries_at_least_two_modifiers() {
        // A single-modifier combination is far more likely to collide with
        // something the focused application already owns.
        let modifiers = ["CmdOrCtrl", "Shift", "Alt", "Super"];
        let present = modifiers
            .iter()
            .filter(|m| DEFAULT_SHORTCUT.contains(*m))
            .count();
        assert!(present >= 2, "shortcut is {DEFAULT_SHORTCUT}");
    }
}
