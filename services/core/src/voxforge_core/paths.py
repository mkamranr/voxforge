"""Path safety primitives.

Spec section 7 requires path traversal guards on every user-supplied filename,
fuzzed in tests. This module is the single place that logic lives; nothing
elsewhere should be joining a user-controlled string onto a base directory by
hand.
"""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path, PurePosixPath, PureWindowsPath

__all__ = ["PathTraversalError", "is_safe_component", "safe_join"]

# Characters that are illegal in Windows filenames and are used in traversal
# tricks elsewhere. We reject them on every platform so that a project created
# on Linux stays portable to Windows.
_FORBIDDEN_CHARS = frozenset('<>:"|?*\x00')

# Windows reserved device names. Reserved with or without an extension, and
# case-insensitively.
_WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


class PathTraversalError(ValueError):
    """A user-supplied path component tried to escape its base directory."""


def is_safe_component(component: str) -> bool:
    """Return whether ``component`` is safe to use as a single path segment.

    Rejects empty strings, ``.`` and ``..``, absolute paths, anything holding a
    separator, Windows drive letters, Windows reserved device names, control
    characters, and trailing dots or spaces (which Windows silently strips,
    turning ``foo.`` into ``foo``).
    """
    if not component or component in {".", ".."}:
        return False

    # Normalise first: NFKC folds characters that render like separators but
    # are not, which is a known way to slip past naive checks.
    normalised = unicodedata.normalize("NFKC", component)
    if normalised != component:
        return False

    if any(char in _FORBIDDEN_CHARS for char in component):
        return False
    if any(ord(char) < 0x20 for char in component):
        return False

    # Separators, on either platform's rules.
    if "/" in component or "\\" in component:
        return False

    # Windows strips these, so "evil. " and "evil" collide.
    if component != component.rstrip(". "):
        return False

    # Drive letters and UNC-ish prefixes.
    if PureWindowsPath(component).drive or PurePosixPath(component).is_absolute():
        return False
    if PureWindowsPath(component).is_absolute():
        return False

    return component.split(".")[0].upper() not in _WINDOWS_RESERVED


def safe_join(base: Path, *components: str) -> Path:
    """Join ``components`` onto ``base``, refusing anything that escapes it.

    Every component is validated individually by :func:`is_safe_component`, and
    the resolved result is then re-checked against the resolved base. The second
    check is what catches symlinks pointing outside the tree, which per-component
    validation cannot see.

    Raises:
        PathTraversalError: if any component is unsafe or the result escapes
            ``base``.
    """
    if not components:
        raise PathTraversalError("at least one path component is required")

    for component in components:
        if not is_safe_component(component):
            raise PathTraversalError(f"unsafe path component: {component!r}")

    base_resolved = Path(base).resolve()
    candidate = base_resolved.joinpath(*components)

    # strict=False so this works for paths that do not exist yet, which is the
    # common case when we are about to create a file.
    resolved = candidate.resolve(strict=False)

    if resolved != base_resolved and base_resolved not in resolved.parents:
        raise PathTraversalError(
            f"resolved path {resolved} escapes base directory {base_resolved}"
        )

    return resolved


def default_data_dir() -> Path:
    """The default VoxForge data directory, ``~/.voxforge``.

    Honours ``VOXFORGE_DATA_DIR`` when set so that tests and portable installs
    can relocate it without touching the user's home directory.
    """
    override = os.environ.get("VOXFORGE_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return (Path.home() / ".voxforge").resolve()
