"""The managed Python environment is what ADR-003 promises.

These are assertions about the environment the test suite is running in, not
about application code. They fail loudly if someone runs the suite against a
system interpreter or a stale venv, which otherwise produces confusing
downstream errors.
"""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_interpreter_is_the_app_owned_venv() -> None:
    """Spec section 4: never touch the system Python.

    Asserted on ``sys.prefix`` rather than ``sys.executable``: the venv's
    ``python3`` is a symlink, so resolving it yields uv's shared base
    interpreter outside the repository. ``sys.prefix`` is the venv root itself.
    """
    assert sys.prefix != sys.base_prefix, "not running inside a virtualenv"

    prefix = Path(sys.prefix).resolve()
    assert prefix.is_relative_to(REPO_ROOT), (
        f"venv is at {prefix}, outside {REPO_ROOT}. "
        "Run `bash scripts/bootstrap.sh` and use `uv run pytest`."
    )


def test_base_interpreter_is_uv_managed_not_the_system_one() -> None:
    """The base interpreter must be one uv provisioned, per ADR-003."""
    base = Path(sys.base_prefix).resolve()
    system_locations = (
        Path("/usr/bin"),
        Path("/usr/lib"),
        Path("/Library/Frameworks/Python.framework"),
        Path("/System/Library/Frameworks/Python.framework"),
    )
    for location in system_locations:
        assert not base.is_relative_to(location), (
            f"venv was built from the system interpreter at {base}. "
            "ADR-003 requires a uv-provisioned interpreter."
        )


def test_interpreter_is_the_one_asked_for() -> None:
    """The pinned version, or the one a CI matrix job asks for with UV_PYTHON.

    Without the second case the matrix could claim a version it never ran:
    the 3.12 jobs once synced 3.12 and then tested 3.11 from .python-version.
    """
    wanted = os.environ.get("UV_PYTHON") or (
        (REPO_ROOT / ".python-version").read_text().strip()
    )
    assert platform.python_version().startswith(f"{wanted}."), (
        f"asked for {wanted}, interpreter is {platform.python_version()}"
    )


def test_interpreter_satisfies_the_spec_range() -> None:
    """Spec section 4 allows 3.11 to 3.12 inclusive."""
    assert (3, 11) <= sys.version_info[:2] <= (3, 12)


def test_workspace_packages_are_importable() -> None:
    import voxforge_api
    import voxforge_core

    assert voxforge_core.__version__
    assert voxforge_api.__version__


def test_workspace_packages_are_installed_from_the_working_tree() -> None:
    """An editable install, not a stale copy in site-packages."""
    import voxforge_core

    module_path = Path(voxforge_core.__file__).resolve()
    assert module_path.is_relative_to(REPO_ROOT / "services" / "core" / "src"), (
        f"voxforge_core resolved to {module_path}; expected the working tree. "
        "Run `uv sync`."
    )


def test_torch_is_absent_from_tier_zero() -> None:
    """ADR-004: Tier 0 is ONNX/GGUF and must not pull in PyTorch.

    PyTorch publishes no macOS x86_64 wheels past 2.2.x, so a torch dependency
    creeping into the default dependency set would silently break installation
    on this platform. Fail here instead, where the message is clear.
    """
    import importlib.util

    assert importlib.util.find_spec("torch") is None, (
        "torch is installed in the default environment. Tier-0 engines must be "
        "ONNX/GGUF only -- see docs/decisions/ADR-004-tier0-cpu-engine-tier.md."
    )
