"""Contract tests for /v1/voices.

Spec §10 wants one smoke test per router asserting status codes and response
shape. The consent cases go beyond a smoke test on purpose: §6.1 is the part of
this API that must not be possible to get wrong.
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def create(client: TestClient, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": "Narrator",
        "engine_id": "piper",
        "engine_voice_id": "en_US-lessac-medium",
        "consent_class": "synthetic",
    }
    payload.update(overrides)
    response = client.post("/v1/voices", json=payload)
    return {"status": response.status_code, "body": response.json()}


class TestCreate:
    def test_creates_a_profile(self, client: TestClient) -> None:
        result = create(client)
        assert result["status"] == 201
        assert result["body"]["name"] == "Narrator"  # type: ignore[index]

    def test_consent_class_is_required(self, client: TestClient) -> None:
        """There is no route that creates a profile without one.

        Spec §6.1 asks for consent in the data model; an API that lets it be
        omitted would make the column's NOT NULL a trap rather than a design.
        """
        response = client.post(
            "/v1/voices",
            json={
                "name": "Sneaky",
                "engine_id": "piper",
                "engine_voice_id": "v",
            },
        )
        assert response.status_code == 422

    def test_an_unknown_consent_class_is_rejected(self, client: TestClient) -> None:
        assert create(client, consent_class="probably_fine")["status"] == 422

    def test_documented_consent_needs_a_reference(self, client: TestClient) -> None:
        result = create(client, consent_class="documented_consent")
        assert result["status"] == 422
        assert "consent_reference" in str(result["body"])

    def test_licensed_needs_a_reference(self, client: TestClient) -> None:
        assert create(client, consent_class="licensed")["status"] == 422

    def test_a_blank_reference_does_not_satisfy_it(self, client: TestClient) -> None:
        assert (
            create(client, consent_class="licensed", consent_reference="   ")["status"]
            == 422
        )

    def test_a_real_reference_is_accepted(self, client: TestClient) -> None:
        result = create(
            client,
            consent_class="documented_consent",
            consent_reference="Signed release, 2026-03-04",
        )
        assert result["status"] == 201
        assert result["body"]["consent_class"] == "documented_consent"  # type: ignore[index]

    def test_self_asserted_classes_need_no_reference(self, client: TestClient) -> None:
        assert create(client, consent_class="own_voice")["status"] == 201

    def test_a_duplicate_name_is_a_conflict_not_a_crash(
        self, client: TestClient
    ) -> None:
        create(client)
        assert create(client)["status"] == 409

    def test_a_blank_name_is_rejected(self, client: TestClient) -> None:
        assert create(client, name="   ")["status"] == 422


class TestReadAndUpdate:
    def test_lists_profiles(self, client: TestClient) -> None:
        create(client)
        response = client.get("/v1/voices")
        assert response.status_code == 200
        assert len(response.json()) == 1

    def test_returns_an_empty_list_when_there_are_none(
        self, client: TestClient
    ) -> None:
        assert client.get("/v1/voices").json() == []

    def test_gets_one(self, client: TestClient) -> None:
        created = create(client)["body"]
        response = client.get(f"/v1/voices/{created['id']}")  # type: ignore[index]
        assert response.status_code == 200

    def test_unknown_id_is_404(self, client: TestClient) -> None:
        assert client.get("/v1/voices/nope").status_code == 404

    def test_updates_the_name(self, client: TestClient) -> None:
        created = create(client)["body"]
        response = client.patch(
            f"/v1/voices/{created['id']}",
            json={"name": "Renamed"},  # type: ignore[index]
        )
        assert response.status_code == 200
        assert response.json()["name"] == "Renamed"

    def test_the_consent_class_cannot_be_changed(self, client: TestClient) -> None:
        """Immutable by design, not by omission.

        Every take already generated records the class that applied when it was
        made. Letting the profile's claim drift away from those manifests would
        make them lie about audio that already exists.
        """
        created = create(client)["body"]
        response = client.patch(
            f"/v1/voices/{created['id']}",  # type: ignore[index]
            json={"consent_class": "own_voice"},
        )
        assert response.status_code == 200
        assert response.json()["consent_class"] == "synthetic"

    def test_deletes(self, client: TestClient) -> None:
        created = create(client)["body"]
        assert client.delete(f"/v1/voices/{created['id']}").status_code == 204  # type: ignore[index]
        assert client.get(f"/v1/voices/{created['id']}").status_code == 404  # type: ignore[index]

    def test_deleting_something_absent_is_404(self, client: TestClient) -> None:
        assert client.delete("/v1/voices/nope").status_code == 404


class TestShape:
    def test_the_response_carries_the_consent_record(self, client: TestClient) -> None:
        # §6.1: shown on every card. The card cannot show what the API omits.
        body = create(client)["body"]
        assert "consent_class" in body  # type: ignore[operator]
        assert "consent_reference" in body  # type: ignore[operator]

    def test_consent_is_serialised_as_a_readable_value(
        self, client: TestClient
    ) -> None:
        assert create(client)["body"]["consent_class"] == "synthetic"  # type: ignore[index]
