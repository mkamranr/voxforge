"""The container boundary, held in place by a test (ADR-018).

``compose.yaml`` is where loopback-only exposure now lives. A one-character
edit -- ``127.0.0.1:8756:8756`` to ``8756:8756`` -- would publish the backend to
every network the host is on, and nothing else in the test suite would notice.
These tests read the file and the Dockerfiles and refuse that edit, along with
the other ways a container could quietly gain reach.

They need no Docker: a build is the wrong place to learn the file was unsafe.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "compose.yaml"
DOCKERFILES = [
    ROOT / "services" / "api" / "Dockerfile",
    ROOT / "services" / "engines" / "Dockerfile",
]
ENGINES = sorted(
    p.parent.name for p in (ROOT / "services" / "engines").glob("*/manifest.yaml")
)


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    loaded = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _services(compose: dict[str, Any]) -> dict[str, dict[str, Any]]:
    services = compose["services"]
    assert isinstance(services, dict)
    return services


def _engine_services(compose: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n: s for n, s in _services(compose).items() if n.startswith("engine-")}


class TestExposure:
    def test_every_published_port_is_bound_to_loopback(
        self, compose: dict[str, Any]
    ) -> None:
        for name, service in _services(compose).items():
            for port in service.get("ports", []):
                assert isinstance(port, str), f"{name}: use the short string form"
                assert port.startswith("127.0.0.1:"), f"{name} publishes {port!r}"

    def test_only_the_api_publishes_anything(self, compose: dict[str, Any]) -> None:
        publishing = [n for n, s in _services(compose).items() if s.get("ports")]
        assert publishing == ["api"]

    def test_no_service_uses_host_networking(self, compose: dict[str, Any]) -> None:
        for name, service in _services(compose).items():
            assert service.get("network_mode") is None, name

    def test_engines_are_only_on_the_internal_network(
        self, compose: dict[str, Any]
    ) -> None:
        networks = compose["networks"]
        for name, service in _engine_services(compose).items():
            for network in service["networks"]:
                assert networks[network].get("internal") is True, (
                    f"{name} is on {network!r}, which has a route out"
                )


class TestHardening:
    @pytest.mark.parametrize(
        "key", ["read_only", "cap_drop", "security_opt", "init", "privileged"]
    )
    def test_every_service_is_hardened(self, compose: dict[str, Any], key: str) -> None:
        for name, service in _services(compose).items():
            if key == "privileged":
                assert not service.get("privileged"), name
            elif key == "cap_drop":
                assert service.get("cap_drop") == ["ALL"], name
            elif key == "security_opt":
                assert "no-new-privileges:true" in service.get("security_opt", []), name
            else:
                assert service.get(key) is True, f"{name}: {key}"

    def test_no_service_mounts_the_docker_socket(self, compose: dict[str, Any]) -> None:
        for name, service in _services(compose).items():
            for volume in service.get("volumes", []):
                assert "docker.sock" not in str(volume), name

    def test_host_folders_are_mounted_read_only(self, compose: dict[str, Any]) -> None:
        for name, service in _services(compose).items():
            for volume in service.get("volumes", []):
                source = str(volume).split(":", 1)[0]
                if source.startswith(("$", ".", "/", "~")):
                    assert str(volume).endswith(":ro"), f"{name}: {volume}"


class TestEngines:
    @pytest.mark.parametrize("engine", ENGINES)
    def test_every_engine_has_a_service_at_its_manifest_endpoint(
        self, compose: dict[str, Any], engine: str
    ) -> None:
        manifest = yaml.safe_load(
            (ROOT / "services" / "engines" / engine / "manifest.yaml").read_text(
                encoding="utf-8"
            )
        )
        host, _, port = str(manifest["endpoint"]).partition(":")
        service = _services(compose).get(host)
        assert service is not None, f"no compose service named {host!r}"
        assert service["build"]["args"]["ENGINE"] == engine
        assert port == "7700"

    @pytest.mark.parametrize("engine", ENGINES)
    def test_the_api_image_ships_every_engine_manifest(self, engine: str) -> None:
        dockerfile = (ROOT / "services" / "api" / "Dockerfile").read_text(
            encoding="utf-8"
        )
        assert f"services/engines/{engine}/manifest.yaml" in dockerfile

    def test_every_service_shares_the_data_volume_at_the_same_path(
        self, compose: dict[str, Any]
    ) -> None:
        """Paths in engine messages must mean the same file in every container."""
        for name, service in _services(compose).items():
            assert "voxforge-data:/data" in service["volumes"], name


class TestImages:
    @pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: p.parent.name)
    def test_base_images_are_pinned_by_digest(self, dockerfile: Path) -> None:
        text = dockerfile.read_text(encoding="utf-8")
        images = re.findall(r"^ARG \w+_IMAGE=(\S+)$", text, flags=re.MULTILINE)
        assert images, "base images are declared as ARG *_IMAGE"
        for image in images:
            assert re.search(r"@sha256:[0-9a-f]{64}$", image), image
        for line in re.findall(r"^FROM (\S+)", text, flags=re.MULTILINE):
            assert line.startswith("${") or "@sha256:" in line, line

    @pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: p.parent.name)
    def test_images_run_as_the_shared_unprivileged_user(self, dockerfile: Path) -> None:
        text = dockerfile.read_text(encoding="utf-8")
        assert "--uid 10001" in text
        users = re.findall(r"^USER (\S+)$", text, flags=re.MULTILINE)
        assert users and users[-1] == "voxforge"

    @pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: p.parent.name)
    def test_images_select_the_container_runtime(self, dockerfile: Path) -> None:
        assert "VOXFORGE_RUNTIME=container" in dockerfile.read_text(encoding="utf-8")

    @pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: p.parent.name)
    def test_the_command_is_exec_form(self, dockerfile: Path) -> None:
        """No shell between PID 1 and the server, and no string to interpolate."""
        commands = re.findall(
            r"^CMD (.+)$", dockerfile.read_text(encoding="utf-8"), re.M
        )
        assert commands
        assert commands[-1].startswith("[")
        assert '"sh"' not in commands[-1]


class TestSeparationIsOptIn:
    """ADR-020: separation costs more than the north star allows, so it is opt-in.

    At the stack level that means its image is not built or started by a plain
    `docker compose up`, and nothing waits for it.
    """

    def test_the_separator_is_behind_its_profile(self, compose: dict[str, Any]) -> None:
        assert _services(compose)["engine-demucs"].get("profiles") == ["separation"]

    def test_nothing_depends_on_it(self, compose: dict[str, Any]) -> None:
        for name, service in _services(compose).items():
            depends = service.get("depends_on") or {}
            assert "engine-demucs" not in depends, name

    def test_every_other_engine_starts_by_default(
        self, compose: dict[str, Any]
    ) -> None:
        for name, service in _engine_services(compose).items():
            if name != "engine-demucs":
                assert not service.get("profiles"), name


HEADLESS = ROOT / "compose.headless.yaml"


class _ComposeLoader(yaml.SafeLoader):
    """Reads compose's `!override` and `!reset` merge tags as plain values."""


def _plain(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    return loader.construct_scalar(node)  # type: ignore[arg-type]


_ComposeLoader.add_constructor("!override", _plain)
_ComposeLoader.add_constructor("!reset", _plain)


@pytest.fixture(scope="module")
def headless() -> dict[str, Any]:
    loaded = yaml.load(HEADLESS.read_text(encoding="utf-8"), Loader=_ComposeLoader)  # noqa: S506
    assert isinstance(loaded, dict)
    return loaded


class TestHeadless:
    """ADR-029: the one file that widens the publish, and what it must bring."""

    def test_it_touches_only_the_api(self, headless: dict[str, Any]) -> None:
        assert list(headless["services"]) == ["api"]

    def test_the_wider_publish_replaces_the_loopback_one(self) -> None:
        # Without !override compose appends, and two publishes of one port
        # collide at start-up.
        assert "ports: !override" in HEADLESS.read_text(encoding="utf-8")

    def test_it_exposes_and_demands_a_key(self, headless: dict[str, Any]) -> None:
        environment = headless["services"]["api"]["environment"]
        assert environment["VOXFORGE_EXPOSE"] == "1"
        # `:?` makes compose refuse to start when the key is unset.
        assert environment["VOXFORGE_API_KEY"].startswith("${VOXFORGE_API_KEY:?")

    def test_the_main_file_still_publishes_loopback_only(
        self, compose: dict[str, Any]
    ) -> None:
        # The wider publish lives in the override alone; the default stays
        # closed, which is what the desktop app runs.
        ports = _services(compose)["api"]["ports"]
        assert all(port.startswith("127.0.0.1:") for port in ports)
