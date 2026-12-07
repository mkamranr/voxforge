"""Which origins may talk to the backend.

The packaged desktop app is one of them, and it was not always. The original
comment on this list asserted that a packaged build is same-origin with the
backend and therefore needs no entry. That is false: the tauri:// asset
protocol serves bundled files, so a same-origin request for /healthz gets
index.html back with a 200, and the UI reported "malformed JSON" while the
backend was running fine. The UI now calls the backend by its real address,
which is cross-origin, which is why these entries exist.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from voxforge_api.app import _ALLOWED_ORIGINS

#: macOS and Linux use the custom scheme; Windows uses http://tauri.localhost
#: because WebView2 will not register one. Both spellings must work or the app
#: is broken on one family of platforms only -- the worst kind of gap, because
#: it passes on whichever machine the developer happens to use.
PACKAGED_ORIGINS = ("tauri://localhost", "http://tauri.localhost")
DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")


@pytest.mark.parametrize("origin", [*PACKAGED_ORIGINS, *DEV_ORIGINS])
def test_an_allowed_origin_gets_the_header_back(
    client: TestClient, origin: str
) -> None:
    response = client.get("/healthz", headers={"Origin": origin})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin


@pytest.mark.parametrize("origin", PACKAGED_ORIGINS)
def test_the_packaged_app_may_preflight_a_write(
    client: TestClient, origin: str
) -> None:
    """A GET being allowed is not enough; the app also POSTs."""
    response = client.options(
        "/v1/voices",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "POST" in response.headers["access-control-allow-methods"]


def test_an_unrelated_origin_is_not_allowed(client: TestClient) -> None:
    """The list stays a list. A wildcard here would be a wildcard forever."""
    response = client.get("/healthz", headers={"Origin": "https://example.com"})

    assert "access-control-allow-origin" not in response.headers


def test_credentials_are_not_allowed_from_anywhere(client: TestClient) -> None:
    """Nothing to protect yet, and enabling it early would be hard to undo.

    Revisited in M10 with the share PIN and API key gates.
    """
    response = client.get("/healthz", headers={"Origin": PACKAGED_ORIGINS[0]})

    assert "access-control-allow-credentials" not in response.headers


def test_no_wildcard_slipped_into_the_list() -> None:
    """A reader should be able to check every entry, not trust a policy."""
    assert "*" not in _ALLOWED_ORIGINS
    assert all(
        origin.startswith(
            ("http://localhost", "http://127.0.0.1", "tauri://", "http://tauri.")
        )
        for origin in _ALLOWED_ORIGINS
    ), _ALLOWED_ORIGINS
