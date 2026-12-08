"""The access gates (spec section 7, ADR-029).

Closed is today's behaviour and needs nothing. Exposed, the API key opens
everything, the share PIN opens consumption routes only, and a route nobody
classed opens for nobody.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import voxforge_api.routers as routers_package
from voxforge_api.access import AccessClass, access_of
from voxforge_api.access.sharing import LOCKOUT_S, MAX_FAILURES, PinCheck, Sharing
from voxforge_api.app import create_app
from voxforge_core import Settings, get_settings

KEY = "k" * 40
CONSUMPTION = "/v1/voices"
ADMINISTRATION = "/v1/sharing"


def _all_routes() -> list[tuple[str, APIRoute | APIWebSocketRoute]]:
    found: list[tuple[str, APIRoute | APIWebSocketRoute]] = []
    for module in pkgutil.iter_modules(routers_package.__path__):
        loaded = importlib.import_module(f"voxforge_api.routers.{module.name}")
        router = getattr(loaded, "router", None)
        if isinstance(router, APIRouter):
            found.extend(
                (module.name, route)
                for route in router.routes
                if isinstance(route, APIRoute | APIWebSocketRoute)
            )
    return found


def test_every_route_has_an_access_class() -> None:
    unclassed = [
        f"{module}: {route.path} ({route.endpoint.__name__})"
        for module, route in _all_routes()
        if access_of(route.endpoint) is None
    ]
    assert unclassed == [], "mark these with @access(...):\n" + "\n".join(unclassed)


@pytest.mark.parametrize(
    "path",
    ["/v1/transcribe", "/v1/dubs", "/v1/books", "/v1/batches", "/v1/jobs"],
)
def test_routes_that_take_host_paths_are_administration(path: str) -> None:
    posts = [
        route
        for _module, route in _all_routes()
        if isinstance(route, APIRoute)
        and route.path == path
        and "POST" in route.methods
    ]
    assert posts
    assert all(access_of(r.endpoint) is AccessClass.ADMINISTRATION for r in posts)


def test_only_health_is_open() -> None:
    open_routes = [
        route.path
        for _module, route in _all_routes()
        if access_of(route.endpoint) is AccessClass.OPEN
    ]
    assert open_routes == ["/healthz"]


@pytest.fixture
def exposed(tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        manage_worker=False,
        expose=True,
        api_key=KEY,
    )
    get_settings.cache_clear()
    with TestClient(create_app(settings=settings)) as client:
        yield client
    get_settings.cache_clear()


def _key() -> dict[str, str]:
    return {"Authorization": f"Bearer {KEY}"}


def _pin(client: TestClient) -> str:
    response = client.post("/v1/sharing", headers=_key())
    assert response.status_code == 201
    return str(response.json()["pin"])


class TestClosed:
    def test_needs_no_credential(self, client: TestClient) -> None:
        assert client.get(CONSUMPTION).status_code == 200
        assert client.get(ADMINISTRATION).status_code == 200

    def test_health_is_complete(self, client: TestClient) -> None:
        assert "data_dir" in client.get("/healthz").json()

    def test_sharing_refuses_to_make_a_pin_nobody_could_use(
        self, client: TestClient
    ) -> None:
        response = client.post("/v1/sharing")
        assert response.status_code == 409
        assert "not exposed" in response.json()["detail"]

    def test_the_docs_are_served(self, client: TestClient) -> None:
        assert client.get("/openapi.json").status_code == 200


class TestExposedWithTheKey:
    def test_reaches_consumption_and_administration(self, exposed: TestClient) -> None:
        assert exposed.get(CONSUMPTION, headers=_key()).status_code == 200
        assert exposed.get(ADMINISTRATION, headers=_key()).status_code == 200

    def test_a_wrong_key_is_refused(self, exposed: TestClient) -> None:
        response = exposed.get(CONSUMPTION, headers={"Authorization": "Bearer nope"})
        assert response.status_code == 401

    def test_health_is_complete_with_the_key(self, exposed: TestClient) -> None:
        assert "data_dir" in exposed.get("/healthz", headers=_key()).json()


class TestExposedWithoutACredential:
    def test_is_refused_and_told_how(self, exposed: TestClient) -> None:
        response = exposed.get(CONSUMPTION)
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert "API key or PIN" in response.json()["detail"]

    def test_health_says_only_that_it_is_up(self, exposed: TestClient) -> None:
        response = exposed.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    def test_the_docs_are_not_served(self, exposed: TestClient) -> None:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert exposed.get(path, headers=_key()).status_code == 404


class TestExposedWithThePin:
    def test_reaches_consumption(self, exposed: TestClient) -> None:
        pin = _pin(exposed)
        response = exposed.get(CONSUMPTION, headers={"X-VoxForge-PIN": pin})
        assert response.status_code == 200

    def test_does_not_reach_administration(self, exposed: TestClient) -> None:
        pin = _pin(exposed)
        response = exposed.get(ADMINISTRATION, headers={"X-VoxForge-PIN": pin})
        assert response.status_code == 403
        assert "API key" in response.json()["detail"]

    def test_a_wrong_pin_is_refused(self, exposed: TestClient) -> None:
        pin = _pin(exposed)
        wrong = f"{(int(pin) + 1) % 1_000_000:06d}"
        response = exposed.get(CONSUMPTION, headers={"X-VoxForge-PIN": wrong})
        assert response.status_code == 401

    def test_guessing_locks_the_peer_out(self, exposed: TestClient) -> None:
        pin = _pin(exposed)
        wrong = f"{(int(pin) + 1) % 1_000_000:06d}"
        for _ in range(MAX_FAILURES):
            exposed.get(CONSUMPTION, headers={"X-VoxForge-PIN": wrong})
        # Locked: even the right PIN is refused until the lockout ends.
        response = exposed.get(CONSUMPTION, headers={"X-VoxForge-PIN": pin})
        assert response.status_code == 429

    def test_turning_sharing_off_forgets_the_pin(self, exposed: TestClient) -> None:
        pin = _pin(exposed)
        assert exposed.delete("/v1/sharing", headers=_key()).status_code == 204
        response = exposed.get(CONSUMPTION, headers={"X-VoxForge-PIN": pin})
        assert response.status_code == 401

    def test_a_new_pin_replaces_the_old(self, exposed: TestClient) -> None:
        first = _pin(exposed)
        second = _pin(exposed)
        if first != second:
            response = exposed.get(CONSUMPTION, headers={"X-VoxForge-PIN": first})
            assert response.status_code == 401

    def test_the_pin_is_never_readable_again(self, exposed: TestClient) -> None:
        _pin(exposed)
        status = exposed.get("/v1/sharing", headers=_key()).json()
        assert status == {"exposed": True, "enabled": True}


class TestWebSockets:
    def test_refused_without_a_credential(self, exposed: TestClient) -> None:
        with (
            pytest.raises(WebSocketDisconnect),
            exposed.websocket_connect("/v1/synthesize/stream") as socket,
        ):
            socket.receive_text()

    def test_the_key_as_a_subprotocol_is_accepted(self, exposed: TestClient) -> None:
        protocols = ["voxforge", f"voxforge.key.{KEY}"]
        with exposed.websocket_connect(
            "/v1/synthesize/stream", subprotocols=protocols
        ) as socket:
            # The server picks the plain protocol, never echoing the key.
            assert socket.accepted_subprotocol == "voxforge"

    def test_closed_needs_no_subprotocol(self, client: TestClient) -> None:
        with client.websocket_connect("/v1/synthesize/stream") as socket:
            assert socket.accepted_subprotocol is None


def test_an_unclassed_route_is_refused_when_exposed(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        manage_worker=False,
        expose=True,
        api_key=KEY,
    )
    app = create_app(settings=settings)

    @app.get("/v1/forgotten")
    def forgotten() -> dict[str, str]:
        return {"oops": "yes"}

    with TestClient(app) as client:
        response = client.get("/v1/forgotten", headers=_key())
    assert response.status_code == 403
    assert "no access class" in response.json()["detail"]


class TestSharingLockout:
    def test_locks_after_the_limit_and_unlocks_after_the_wait(self) -> None:
        now = [0.0]
        sharing = Sharing(clock=lambda: now[0])
        pin = sharing.enable()
        wrong = f"{(int(pin) + 1) % 1_000_000:06d}"
        for _ in range(MAX_FAILURES):
            assert sharing.check("peer", wrong) == PinCheck.REJECTED
        assert sharing.check("peer", pin) == PinCheck.LOCKED
        assert sharing.check("someone-else", pin) == PinCheck.ACCEPTED
        now[0] += LOCKOUT_S + 1
        assert sharing.check("peer", pin) == PinCheck.ACCEPTED

    def test_pins_are_six_digits(self) -> None:
        sharing = Sharing()
        for _ in range(50):
            pin = sharing.enable()
            assert len(pin) == 6
            assert pin.isdigit()

    def test_no_pin_means_nothing_matches(self) -> None:
        assert Sharing().check("peer", "000000") == PinCheck.REJECTED
