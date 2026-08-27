"""Adversarial coverage for the path traversal guard.

Spec section 7: "Path traversal guards on every user-supplied filename. Fuzz
them in tests." Spec section 10 additionally calls out path safety as a pure
function deserving exhaustive coverage including adversarial inputs.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from voxforge_core.paths import (
    PathTraversalError,
    default_data_dir,
    is_safe_component,
    safe_join,
)

# --------------------------------------------------------------------------
# Inputs that must always be rejected.
# --------------------------------------------------------------------------

TRAVERSAL_ATTEMPTS = [
    "..",
    ".",
    "",
    "../etc/passwd",
    "..\\windows\\system32",
    "foo/../../bar",
    "foo/bar",
    "foo\\bar",
    "/etc/passwd",
    "/absolute",
    "\\\\server\\share",
    "C:\\Windows",
    "C:/Windows",
    "c:relative",
    # Null and control bytes truncate C-level path handling.
    "foo\x00.txt",
    "foo\x00/../../etc/passwd",
    "\x01control",
    # Windows strips trailing dots and spaces, so these alias other names.
    "secret.",
    "secret ",
    "secret. ",
    # Windows reserved device names, with and without extensions.
    "CON",
    "con",
    "CON.txt",
    "NUL",
    "COM1",
    "LPT9.wav",
    "aux.mp3",
    # Characters illegal on Windows -- rejected everywhere for portability.
    'quote"',
    "pipe|",
    "star*",
    "question?",
    "lt<",
    "gt>",
    "colon:",
    # Unicode that normalises into a separator or a different name.
    "\uff0e\uff0e",  # fullwidth ..
    "ﬁle",  # ligature -- NFKC-folds to "file", so two names collide
]


@pytest.mark.parametrize("component", TRAVERSAL_ATTEMPTS)
def test_rejects_unsafe_components(component: str) -> None:
    assert is_safe_component(component) is False


@pytest.mark.parametrize("component", TRAVERSAL_ATTEMPTS)
def test_safe_join_raises_on_unsafe_components(tmp_path: Path, component: str) -> None:
    with pytest.raises(PathTraversalError):
        safe_join(tmp_path, component)


# --------------------------------------------------------------------------
# Inputs that must be accepted -- a guard that rejects everything is useless.
# --------------------------------------------------------------------------

VALID_COMPONENTS = [
    "project.voxproj",
    "voice-01",
    "voice_01",
    "take 3.wav",
    "Ünïcödé-näme",
    "日本語",
    "a" * 200,
    "console",  # not reserved: only exact CON/PRN/... are
    "com10",  # only COM1-COM9 are reserved
    "file.tar.gz",
    "-leading-dash",
    ".hidden",
    # U+2044 FRACTION SLASH renders like "/" but is not a separator on any
    # filesystem and is NFKC-stable, so it cannot be a traversal vector. It is a
    # homoglyph *display* concern, which belongs to UI escaping, not to a path
    # guard -- rejecting it here would be security theatre that breaks valid
    # non-ASCII filenames.
    "\u2044slash",
]


@pytest.mark.parametrize("component", VALID_COMPONENTS)
def test_accepts_valid_components(component: str) -> None:
    assert is_safe_component(component) is True


@pytest.mark.parametrize("component", VALID_COMPONENTS)
def test_safe_join_accepts_valid_components(tmp_path: Path, component: str) -> None:
    result = safe_join(tmp_path, component)
    assert result.parent == tmp_path.resolve()
    assert result.name == component


def test_safe_join_nests_multiple_components(tmp_path: Path) -> None:
    result = safe_join(tmp_path, "projects", "demo", "take.wav")
    assert result == tmp_path.resolve() / "projects" / "demo" / "take.wav"


def test_safe_join_requires_at_least_one_component(tmp_path: Path) -> None:
    with pytest.raises(PathTraversalError):
        safe_join(tmp_path)


def test_safe_join_rejects_unsafe_component_anywhere_in_the_chain(
    tmp_path: Path,
) -> None:
    with pytest.raises(PathTraversalError):
        safe_join(tmp_path, "projects", "..", "take.wav")


def test_safe_join_result_need_not_exist(tmp_path: Path) -> None:
    """The common case is building a path we are about to create."""
    result = safe_join(tmp_path, "not-yet", "created.wav")
    assert not result.exists()
    assert result.is_relative_to(tmp_path.resolve())


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlink semantics")
def test_safe_join_rejects_symlink_escaping_the_base(tmp_path: Path) -> None:
    """Per-component validation cannot see this; the resolve check must."""
    base = tmp_path / "base"
    outside = tmp_path / "outside"
    base.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("sensitive")
    (base / "escape").symlink_to(outside, target_is_directory=True)

    with pytest.raises(PathTraversalError):
        safe_join(base, "escape", "secret.txt")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlink semantics")
def test_safe_join_allows_symlink_staying_inside_the_base(tmp_path: Path) -> None:
    base = tmp_path / "base"
    (base / "real").mkdir(parents=True)
    (base / "link").symlink_to(base / "real", target_is_directory=True)

    result = safe_join(base, "link", "take.wav")
    assert result.is_relative_to(base.resolve())


# --------------------------------------------------------------------------
# Fuzzing.
# --------------------------------------------------------------------------

# Module scope, not the ``tmp_path`` fixture: hypothesis re-runs a test body
# many times per invocation, and a function-scoped fixture would be shared
# across all of those examples anyway. Nothing here is written to disk.
_FUZZ_BASE = Path(tempfile.gettempdir(), "voxforge-fuzz-base").resolve()


@settings(max_examples=500)
@given(component=st.text())
def test_fuzz_accepted_components_never_escape(component: str) -> None:
    """The invariant: whatever we accept must land inside the base.

    Generated text is mostly rejected, which is fine -- the property under test
    is that acceptance is never wrong, not that rejection is rare.
    """
    if not is_safe_component(component):
        with pytest.raises(PathTraversalError):
            safe_join(_FUZZ_BASE, component)
        return

    result = safe_join(_FUZZ_BASE, component)
    assert result.is_relative_to(_FUZZ_BASE)
    assert result != _FUZZ_BASE


@settings(max_examples=200)
@given(
    components=st.lists(
        st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=1),
        min_size=1,
        max_size=4,
    )
)
def test_fuzz_multi_component_joins_never_escape(components: list[str]) -> None:
    try:
        result = safe_join(_FUZZ_BASE, *components)
    except PathTraversalError:
        return
    assert result.is_relative_to(_FUZZ_BASE)


@settings(max_examples=200)
@given(
    prefix=st.text(min_size=0, max_size=8),
    suffix=st.text(min_size=0, max_size=8),
)
def test_fuzz_dotdot_is_never_accepted_when_padded(prefix: str, suffix: str) -> None:
    """`..` wrapped in generated text must not sneak through."""
    component = f"{prefix}..{suffix}"
    if is_safe_component(component):
        result = safe_join(_FUZZ_BASE, component)
        assert result.is_relative_to(_FUZZ_BASE)
        assert ".." not in result.relative_to(_FUZZ_BASE).parts


# --------------------------------------------------------------------------
# default_data_dir
# --------------------------------------------------------------------------


def test_default_data_dir_is_home_dot_voxforge(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VOXFORGE_DATA_DIR", raising=False)
    assert default_data_dir() == (Path.home() / ".voxforge").resolve()


def test_default_data_dir_honours_env_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VOXFORGE_DATA_DIR", str(tmp_path / "custom"))
    assert default_data_dir() == (tmp_path / "custom").resolve()


def test_default_data_dir_expands_tilde(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXFORGE_DATA_DIR", "~/vf-custom")
    assert default_data_dir() == (Path.home() / "vf-custom").resolve()


def test_default_data_dir_is_always_absolute(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A relative override would resolve differently under the Tauri sidecar."""
    monkeypatch.setenv("VOXFORGE_DATA_DIR", "relative/path")
    monkeypatch.chdir(tmp_path)
    assert default_data_dir().is_absolute()
