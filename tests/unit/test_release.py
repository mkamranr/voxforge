"""The release copy of compose.yaml, and what a release tag must agree with.

The copy bundled into the desktop and attached to each release is generated
by ``scripts/release-compose.py``. These tests hold it to three things: it is
current, it can only pull (no ``build:``), and apart from that it is the same
stack -- the same publish, networks and hardening as ``compose.yaml``, which
``test_compose.py`` checks in detail.

The version is in four places: the Python project, the Rust workspace, the
Tauri bundle and the copy's default image tag. A release tag is refused by
``release.yml`` unless it matches; this test keeps the four together.
"""

from __future__ import annotations

import importlib.util
import json
import re
import tomllib
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
RELEASED = ROOT / "apps" / "desktop" / "src-tauri" / "resources" / "compose.yaml"
REGISTRY = "ghcr.io/mkamranr/voxforge-"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "release_compose", ROOT / "scripts" / "release-compose.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


def _yaml(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_the_committed_copy_is_current(script: ModuleType) -> None:
    expected = script.render(script.app_version())
    assert RELEASED.read_text(encoding="utf-8") == expected, (
        "run: uv run python scripts/release-compose.py"
    )


def test_the_copy_builds_nothing_and_pulls_what_is_missing() -> None:
    for name, service in _yaml(RELEASED)["services"].items():
        assert "build" not in service, name
        assert service["pull_policy"] == "missing", name


def test_the_copy_is_the_same_stack_less_the_build() -> None:
    source = _yaml(ROOT / "compose.yaml")
    released = _yaml(RELEASED)
    assert released["networks"] == source["networks"]
    assert released["volumes"] == source["volumes"]
    assert released["services"].keys() == source["services"].keys()
    for name, service in source["services"].items():
        expected = {k: v for k, v in service.items() if k not in ("build", "image")}
        actual = {k: v for k, v in released["services"][name].items() if k != "image"}
        assert actual == expected, name


def test_every_image_is_published_under_its_service_name(script: ModuleType) -> None:
    version = script.app_version()
    for path, tag in ((ROOT / "compose.yaml", "dev"), (RELEASED, version)):
        for name, service in _yaml(path)["services"].items():
            assert service["image"] == f"{REGISTRY}{name}:${{VOXFORGE_VERSION:-{tag}}}"


def test_the_version_is_the_same_everywhere(script: ModuleType) -> None:
    version = script.app_version()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    with (ROOT / "Cargo.toml").open("rb") as handle:
        cargo = tomllib.load(handle)
    assert cargo["workspace"]["package"]["version"] == version
    tauri = json.loads(
        (ROOT / "apps" / "desktop" / "src-tauri" / "tauri.conf.json").read_text("utf-8")
    )
    assert tauri["version"] == version
    assert tauri["bundle"]["resources"] == {"resources/compose.yaml": "compose.yaml"}


def test_the_release_workflow_builds_every_service_image() -> None:
    workflow = _yaml(ROOT / ".github" / "workflows" / "release.yml")
    matrix = workflow["jobs"]["build"]["strategy"]["matrix"]
    images = {entry["image"] for entry in matrix["image"]}
    services = set(_yaml(ROOT / "compose.yaml")["services"])
    assert images == services


def test_the_release_workflow_publishes_on_a_version_tag_only() -> None:
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")
    workflow = yaml.safe_load(text)
    # PyYAML reads the bare key `on` as True.
    triggers = workflow.get("on", workflow.get(True))
    assert triggers["push"]["tags"] == ["v*"]
    publish = re.search(r"^  PUBLISH: (.+)$", text, flags=re.MULTILINE)
    assert publish is not None
    assert publish.group(1) == "${{ startsWith(github.ref, 'refs/tags/v') }}"
