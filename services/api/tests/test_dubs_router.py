"""Contract tests for dubbing projects and their segments.

The editing route carries most of the weight. A dub's segments are regenerated
whenever the pipeline re-runs, and a human edit that a re-run silently
overwrites is the failure worth designing against -- so an edit sets a flag,
and the flag is what protects it.
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def _create(client: TestClient, tmp_video: str, **extra: object) -> str:
    response = client.post(
        "/v1/dubs",
        json={"source_path": tmp_video, "target_language": "de", **extra},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


class TestCreate:
    def test_rejects_a_source_that_does_not_exist(self, client: TestClient) -> None:
        """The cheapest possible refusal, before a job is even queued."""
        response = client.post(
            "/v1/dubs",
            json={"source_path": "/nonexistent/clip.mp4", "target_language": "de"},
        )
        assert response.status_code == 404

    def test_rejects_an_empty_target_language(self, client: TestClient) -> None:
        response = client.post(
            "/v1/dubs", json={"source_path": "any/path.mp4", "target_language": ""}
        )
        assert response.status_code == 422

    def test_creates_a_project_and_a_job(
        self, client: TestClient, tmp_video: str
    ) -> None:
        response = client.post(
            "/v1/dubs",
            json={"source_path": tmp_video, "target_language": "de"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["id"]
        assert body["job_id"]
        assert body["target_language"] == "de"

    def test_separation_is_off_unless_asked_for(
        self, client: TestClient, tmp_video: str
    ) -> None:
        """ADR-020's amendment, visible at the API rather than only in the DB."""
        dub_id = _create(client, tmp_video)
        body = client.get(f"/v1/dubs/{dub_id}").json()
        assert body["separate"] is False

    def test_separation_can_be_requested(
        self, client: TestClient, tmp_video: str
    ) -> None:
        dub_id = _create(client, tmp_video, separate=True)
        assert client.get(f"/v1/dubs/{dub_id}").json()["separate"] is True

    def test_rejects_a_bed_level_outside_the_mix(
        self, client: TestClient, tmp_video: str
    ) -> None:
        response = client.post(
            "/v1/dubs",
            json={
                "source_path": tmp_video,
                "target_language": "de",
                "bed_level": 1.5,
            },
        )
        assert response.status_code == 422

    def test_without_a_voice_the_dub_is_subtitles_only(
        self, client: TestClient, tmp_video: str
    ) -> None:
        body = client.get(f"/v1/dubs/{_create(client, tmp_video)}").json()
        assert body["voice_profile_id"] is None
        assert body["output_path"] is None

    def test_records_the_voice_it_will_speak_in(
        self, client: TestClient, tmp_video: str
    ) -> None:
        voice = client.post(
            "/v1/voices",
            json={
                "name": "Thorsten",
                "engine_id": "piper",
                "engine_voice_id": "de_DE-thorsten-medium",
                "consent_class": "synthetic",
            },
        )
        assert voice.status_code == 201, voice.text
        profile_id = voice.json()["id"]

        dub_id = _create(client, tmp_video, voice_profile_id=profile_id)

        assert client.get(f"/v1/dubs/{dub_id}").json()["voice_profile_id"] == (
            profile_id
        )

    def test_an_unknown_voice_is_404_before_anything_is_queued(
        self, client: TestClient, tmp_video: str
    ) -> None:
        response = client.post(
            "/v1/dubs",
            json={
                "source_path": tmp_video,
                "target_language": "de",
                "voice_profile_id": "nope",
            },
        )
        assert response.status_code == 404
        assert "no voice profile" in response.json()["detail"]
        assert client.get("/v1/dubs").json() == []


class TestWatermark:
    def test_cannot_be_disabled_without_a_reason(
        self, client: TestClient, tmp_video: str
    ) -> None:
        response = client.post(
            "/v1/dubs",
            json={
                "source_path": tmp_video,
                "target_language": "de",
                "watermark": False,
            },
        )
        assert response.status_code == 422
        assert "§6.2" in response.text

    def test_can_be_disabled_with_one(self, client: TestClient, tmp_video: str) -> None:
        _create(
            client,
            tmp_video,
            watermark=False,
            watermark_disabled_reason="marked downstream by the broadcaster",
        )


class TestRead:
    def test_lists_nothing_initially(self, client: TestClient) -> None:
        response = client.get("/v1/dubs")
        assert response.status_code == 200
        assert response.json() == []

    def test_lists_what_was_created(self, client: TestClient, tmp_video: str) -> None:
        _create(client, tmp_video)
        assert len(client.get("/v1/dubs").json()) == 1

    def test_an_unknown_id_is_404(self, client: TestClient) -> None:
        assert client.get("/v1/dubs/nope").status_code == 404

    def test_a_new_dub_has_no_segments_yet(
        self, client: TestClient, tmp_video: str
    ) -> None:
        """They arrive when the job's segment stage runs."""
        dub_id = _create(client, tmp_video)
        assert client.get(f"/v1/dubs/{dub_id}").json()["segments"] == []


class TestEditing:
    def test_editing_an_unknown_dub_is_404(self, client: TestClient) -> None:
        response = client.patch("/v1/dubs/nope/segments/0", json={"adapted_text": "x"})
        assert response.status_code == 404

    def test_editing_an_unknown_segment_is_404(
        self, client: TestClient, tmp_video: str
    ) -> None:
        dub_id = _create(client, tmp_video)
        response = client.patch(
            f"/v1/dubs/{dub_id}/segments/99", json={"adapted_text": "x"}
        )
        assert response.status_code == 404

    def test_an_edit_is_stored_and_marked(
        self, client: TestClient, tmp_video: str, seeded_segment: object
    ) -> None:
        """The flag is the point: a re-run must not silently overwrite a human."""
        dub_id = str(seeded_segment)
        response = client.patch(
            f"/v1/dubs/{dub_id}/segments/0",
            json={"adapted_text": "Ein bearbeiteter Satz."},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["adapted_text"] == "Ein bearbeiteter Satz."
        assert body["edited"] is True

    def test_an_empty_edit_is_rejected(
        self, client: TestClient, seeded_segment: object
    ) -> None:
        """Clearing a line is deletion wearing an edit's clothes."""
        response = client.patch(
            f"/v1/dubs/{seeded_segment}/segments/0", json={"adapted_text": "   "}
        )
        assert response.status_code == 422


class TestSubtitleExport:
    def test_an_unknown_dub_is_404(self, client: TestClient) -> None:
        assert client.get("/v1/dubs/nope/subtitles").status_code == 404

    def test_exports_srt_by_default(
        self, client: TestClient, seeded_segment: object
    ) -> None:
        response = client.get(f"/v1/dubs/{seeded_segment}/subtitles")
        assert response.status_code == 200
        assert "-->" in response.text
        assert "00:00:00,000" in response.text

    def test_exports_vtt_when_asked(
        self, client: TestClient, seeded_segment: object
    ) -> None:
        response = client.get(
            f"/v1/dubs/{seeded_segment}/subtitles", params={"format": "vtt"}
        )
        assert response.text.startswith("WEBVTT")

    def test_rejects_an_unknown_format(
        self, client: TestClient, seeded_segment: object
    ) -> None:
        response = client.get(
            f"/v1/dubs/{seeded_segment}/subtitles", params={"format": "ass"}
        )
        assert response.status_code == 422

    def test_dual_language_stacks_source_over_target(
        self, client: TestClient, seeded_segment: object
    ) -> None:
        response = client.get(
            f"/v1/dubs/{seeded_segment}/subtitles", params={"dual": "true"}
        )
        assert "Hello there." in response.text

    def test_exports_the_source_when_nothing_is_translated_yet(
        self, client: TestClient, seeded_segment: object
    ) -> None:
        """A dub mid-pipeline still has subtitles worth seeing."""
        response = client.get(f"/v1/dubs/{seeded_segment}/subtitles")
        assert "Hello there." in response.text


class TestLinting:
    def test_a_segment_carries_its_wrapped_lines(
        self, client: TestClient, seeded_segment: object
    ) -> None:
        body = client.get(f"/v1/dubs/{seeded_segment}").json()
        assert body["segments"][0]["lines"] == ["Hello there."]

    def test_a_compliant_segment_has_no_violations(
        self, client: TestClient, seeded_segment: object
    ) -> None:
        body = client.get(f"/v1/dubs/{seeded_segment}").json()
        assert body["segments"][0]["violations"] == []

    def test_violations_are_computed_from_the_current_text(
        self, client: TestClient, seeded_segment: object
    ) -> None:
        """Computed on read, not stored.

        An edit that breaks the reading rate must show up immediately; a
        stored copy would still describe the text the pipeline produced.
        """
        long_line = "x" * 90
        client.patch(
            f"/v1/dubs/{seeded_segment}/segments/0",
            json={"adapted_text": long_line},
        )
        body = client.get(f"/v1/dubs/{seeded_segment}").json()
        codes = {v["code"] for v in body["segments"][0]["violations"]}
        assert "reading_rate" in codes


class TestSpeakers:
    """M8: what the dub asks for in speakers, and the voices it hands out."""

    def _voice(self, client: TestClient, name: str) -> str:
        response = client.post(
            "/v1/voices",
            json={
                "name": name,
                "engine_id": "piper",
                "engine_voice_id": "de_DE-thorsten-medium",
                "consent_class": "synthetic",
            },
        )
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    def test_detection_is_the_default(self, client: TestClient, tmp_video: str) -> None:
        dub_id = _create(client, tmp_video)
        read = client.get(f"/v1/dubs/{dub_id}").json()
        assert read["speakers_requested"] == "auto"
        assert read["speakers_found"] is None

    def test_a_count_is_recorded(self, client: TestClient, tmp_video: str) -> None:
        dub_id = _create(client, tmp_video, speakers=3)
        assert client.get(f"/v1/dubs/{dub_id}").json()["speakers_requested"] == "3"

    def test_a_silly_count_is_refused_before_anything_is_queued(
        self, client: TestClient, tmp_video: str
    ) -> None:
        for bad in (0, 21, "lots"):
            response = client.post(
                "/v1/dubs",
                json={
                    "source_path": tmp_video,
                    "target_language": "de",
                    "speakers": bad,
                },
            )
            assert response.status_code == 422, bad
        assert client.get("/v1/dubs").json() == []

    def test_the_first_pool_voice_speaks_the_dub(
        self, client: TestClient, tmp_video: str
    ) -> None:
        first, second = self._voice(client, "A"), self._voice(client, "B")
        dub_id = _create(client, tmp_video, voice_pool=[first, second])
        assert client.get(f"/v1/dubs/{dub_id}").json()["voice_profile_id"] == first

    def test_an_unknown_pool_voice_is_404(
        self, client: TestClient, tmp_video: str
    ) -> None:
        response = client.post(
            "/v1/dubs",
            json={
                "source_path": tmp_video,
                "target_language": "de",
                "voice_pool": ["nope"],
            },
        )
        assert response.status_code == 404
