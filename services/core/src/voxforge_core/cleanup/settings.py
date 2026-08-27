"""Persisted cleanup settings, and where the credential lives.

ADR-014 requires the API key to be kept out of the settings file. On macOS and
Windows that means the OS keychain; elsewhere it means a file only the user can
read, which is weaker and is labelled as such rather than quietly pretended
otherwise.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from voxforge_core.cleanup.rules import CleanupRules

__all__ = ["CleanupSettings", "CredentialStore", "load_settings", "save_settings"]

_SERVICE = "app.voxforge.cleanup"


@dataclass
class CleanupSettings:
    """Everything about cleanup except the credential."""

    enabled: bool = False
    base_url: str | None = None
    model: str | None = None
    remove_fillers: bool = True
    replacements: dict[str, str] = field(default_factory=dict)
    #: Recorded when the user acknowledged a non-local endpoint, so re-enabling
    #: an endpoint they already agreed to does not ask again -- but changing it
    #: does.
    acknowledged_url: str | None = None

    def to_rules(self) -> CleanupRules:
        """The rules-pass configuration this implies."""
        return CleanupRules(
            remove_fillers=self.remove_fillers,
            replacements=dict(self.replacements),
        )


def settings_path(data_dir: Path) -> Path:
    """Where cleanup settings are stored."""
    return data_dir / "cleanup.json"


def load_settings(data_dir: Path) -> CleanupSettings:
    """Read settings, falling back to defaults.

    A corrupt file yields defaults rather than an exception: cleanup is
    optional, and a bad settings file must not stop the application starting.
    """
    path = settings_path(data_dir)
    if not path.is_file():
        return CleanupSettings()

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return CleanupSettings()

    if not isinstance(raw, dict):
        return CleanupSettings()

    known = set(CleanupSettings().__dict__)
    return CleanupSettings(**{k: v for k, v in raw.items() if k in known})


def save_settings(data_dir: Path, settings: CleanupSettings) -> None:
    """Write settings.

    The credential is not part of this object and cannot be written here even
    by mistake -- which is the reason it is not a field.
    """
    path = settings_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(asdict(settings), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def _on_macos() -> bool:
    """Whether the macOS keychain is available.

    A function rather than an inline ``sys.platform`` check: mypy narrows that
    to whichever platform it is analysing on, which makes every other branch --
    and the file fallback below -- look unreachable. The runtime needs both.
    """
    platform: str = sys.platform
    return platform == "darwin"


class CredentialStore:
    """Stores the endpoint API key outside the settings file.

    macOS gets the system keychain via ``security``. Everywhere else falls back
    to a 0600 file, which is weaker -- readable by anything running as the user
    -- and ``backend`` says so rather than implying parity.
    """

    def __init__(self, data_dir: Path) -> None:
        """Store credentials for the installation rooted at ``data_dir``."""
        self.data_dir = data_dir

    @property
    def _account(self) -> str:
        """Keychain account name, namespaced by data directory.

        The system keychain is machine-global, so a bare account name would
        make every installation on a machine share one credential -- and would
        let one test see a key another test wrote, which is exactly how this
        was found. A digest of the data directory keeps installations separate
        without putting a filesystem path into the keychain, where it would be
        visible in Keychain Access to anyone reading over a shoulder.
        """
        digest = hashlib.sha256(str(self.data_dir.resolve()).encode()).hexdigest()
        return f"endpoint-api-key:{digest[:16]}"

    @property
    def backend(self) -> str:
        """Which storage is in use. Shown in the UI, not decorative."""
        return "keychain" if _on_macos() else "file"

    @property
    def _fallback_path(self) -> Path:
        return self.data_dir / "cleanup-credential"

    def get(self) -> str | None:
        """Read the stored key, or None."""
        if _on_macos():
            return self._keychain_get()
        return self._file_get()

    def set(self, value: str | None) -> None:
        """Store a key, or clear it when ``value`` is empty."""
        if not value:
            self.clear()
            return
        if _on_macos():
            self._keychain_set(value)
        else:
            self._file_set(value)

    def clear(self) -> None:
        """Remove any stored key."""
        if _on_macos():
            subprocess.run(  # noqa: S603
                [
                    "/usr/bin/security",
                    "delete-generic-password",
                    "-s",
                    _SERVICE,
                    "-a",
                    self._account,
                ],
                capture_output=True,
                check=False,
            )
        self._fallback_path.unlink(missing_ok=True)

    # -- macOS keychain -------------------------------------------------------

    def _keychain_get(self) -> str | None:
        result = subprocess.run(  # noqa: S603
            [
                "/usr/bin/security",
                "find-generic-password",
                "-s",
                _SERVICE,
                "-a",
                self._account,
                "-w",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        return result.stdout.strip() or None if result.returncode == 0 else None

    def _keychain_set(self, value: str) -> None:
        # -U updates in place rather than erroring on an existing entry. The
        # value is passed as an argv element, never through a shell (spec §7).
        subprocess.run(  # noqa: S603
            [
                "/usr/bin/security",
                "add-generic-password",
                "-s",
                _SERVICE,
                "-a",
                self._account,
                "-w",
                value,
                "-U",
            ],
            capture_output=True,
            check=False,
        )

    # -- file fallback --------------------------------------------------------

    def _file_get(self) -> str | None:
        path = self._fallback_path
        if not path.is_file():
            return None
        try:
            return path.read_text(encoding="utf-8").strip() or None
        except OSError:
            return None

    def _file_set(self, value: str) -> None:
        path = self._fallback_path
        path.parent.mkdir(parents=True, exist_ok=True)
        # Created with restrictive permissions from the start rather than
        # chmod'ed afterwards, which would leave a window where the file is
        # world-readable.
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(value)
