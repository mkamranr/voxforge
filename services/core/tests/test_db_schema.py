"""Schema invariants, enforced by the database rather than by the service layer.

Spec section 6 says consent belongs in the data model. These tests are what
make that claim true: they bypass every application code path and go straight
at the tables, because a rule that only the service layer enforces is a rule a
future code path can forget.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from voxforge_core.consent import ConsentClass, requires_reference
from voxforge_core.db import (
    Base,
    Take,
    VoiceProfile,
    create_database_engine,
    session_scope,
)
from voxforge_core.db.models import ModelInstall


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    created = create_database_engine(tmp_path / "test.db")
    Base.metadata.create_all(created)
    return created


def make_profile(**overrides: object) -> VoiceProfile:
    defaults: dict[str, object] = {
        "name": "Narrator",
        "engine_id": "piper",
        "engine_voice_id": "en_US-lessac-medium",
        "consent_class": ConsentClass.SYNTHETIC,
    }
    defaults.update(overrides)
    return VoiceProfile(**defaults)  # type: ignore[arg-type]


def make_take(profile_id: str, **overrides: object) -> Take:
    defaults: dict[str, object] = {
        "profile_id": profile_id,
        "text": "Hello",
        "engine_id": "piper",
        "engine_voice_id": "en_US-lessac-medium",
        "params_hash": "a" * 64,
        "audio_path": "/tmp/take.wav",  # noqa: S108
        "duration_seconds": 1.5,
        "sample_rate": 22050,
        "watermark_scheme": "voxforge-ss-v1",
    }
    defaults.update(overrides)
    return Take(**defaults)  # type: ignore[arg-type]


class TestSqlitePragmas:
    def test_foreign_keys_are_enforced(self, engine: Engine) -> None:
        """SQLite disables these by default.

        A schema that declares constraints the database declines to apply is
        worse than one with no constraints, because the code trusts them.
        """
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 1

    def test_write_ahead_logging_is_on(self, engine: Engine) -> None:
        # Without WAL, a long synthesis holding a write blocks the UI's reads,
        # which presents to the user as a freeze rather than as a lock.
        with engine.connect() as connection:
            mode = connection.execute(text("PRAGMA journal_mode")).scalar()
        assert str(mode).lower() == "wal"


class TestConsentIsRequired:
    def test_a_profile_without_consent_is_rejected_by_the_database(
        self, engine: Engine
    ) -> None:
        """The central invariant of spec section 6.1.

        Asserted against the table, not the API, so that no future code path --
        an import, a migration, a fixture -- can create a profile without a
        consent record.
        """
        with pytest.raises(IntegrityError), engine.connect() as connection:
            connection.execute(
                text(
                    "INSERT INTO voice_profile "
                    "(id, name, engine_id, engine_voice_id, settings_json, "
                    " created_at, updated_at) "
                    "VALUES ('x', 'n', 'piper', 'v', '{}', "
                    "        '2026-01-01', '2026-01-01')"
                )
            )

    @pytest.mark.parametrize(
        "consent_class",
        [ConsentClass.OWN_VOICE, ConsentClass.SYNTHETIC],
    )
    def test_self_asserted_classes_need_no_reference(
        self, engine: Engine, consent_class: ConsentClass
    ) -> None:
        with session_scope(engine) as session:
            session.add(make_profile(consent_class=consent_class))

        with session_scope(engine) as session:
            assert session.query(VoiceProfile).count() == 1

    @pytest.mark.parametrize(
        "consent_class",
        [ConsentClass.DOCUMENTED_CONSENT, ConsentClass.LICENSED],
    )
    def test_external_claims_require_a_reference(
        self, engine: Engine, consent_class: ConsentClass
    ) -> None:
        """A claim about an external artifact needs something pointing at it.

        "I have documented consent" with no reference is an assertion, not a
        record, and it is exactly the field that matters if the claim is ever
        questioned.
        """
        assert requires_reference(consent_class)

        with pytest.raises(IntegrityError), session_scope(engine) as session:
            session.add(make_profile(consent_class=consent_class))

    @pytest.mark.parametrize("reference", ["", "   ", "\t\n"])
    def test_a_blank_reference_does_not_satisfy_the_requirement(
        self, engine: Engine, reference: str
    ) -> None:
        # Whitespace passes a NOT NULL check and satisfies nobody.
        with pytest.raises(IntegrityError), session_scope(engine) as session:
            session.add(
                make_profile(
                    consent_class=ConsentClass.LICENSED, consent_reference=reference
                )
            )

    def test_a_real_reference_is_accepted(self, engine: Engine) -> None:
        with session_scope(engine) as session:
            session.add(
                make_profile(
                    consent_class=ConsentClass.DOCUMENTED_CONSENT,
                    consent_reference="Signed release, 2026-03-04, on file",
                )
            )
        with session_scope(engine) as session:
            profile = session.query(VoiceProfile).one()
            assert profile.consent_class is ConsentClass.DOCUMENTED_CONSENT

    def test_an_unknown_consent_class_is_rejected(self, engine: Engine) -> None:
        with pytest.raises(IntegrityError), engine.connect() as connection:
            connection.execute(
                text(
                    "INSERT INTO voice_profile "
                    "(id, name, engine_id, engine_voice_id, consent_class, "
                    " settings_json, created_at, updated_at) "
                    "VALUES ('x', 'n', 'piper', 'v', 'probably_fine', '{}', "
                    "        '2026-01-01', '2026-01-01')"
                )
            )


class TestWatermarkIsAccountedFor:
    def test_a_marked_take_is_accepted(self, engine: Engine) -> None:
        with session_scope(engine) as session:
            profile = make_profile()
            session.add(profile)
            session.flush()
            session.add(make_take(profile.id))

    def test_an_unmarked_take_needs_a_recorded_reason(self, engine: Engine) -> None:
        """Spec section 6.2: disabling is explicit and logged.

        Unmarked audio may exist. Unaccounted-for unmarked audio may not.
        """
        with session_scope(engine) as session:
            profile = make_profile()
            session.add(profile)
            session.flush()
            profile_id = profile.id

        with pytest.raises(IntegrityError), session_scope(engine) as session:
            session.add(make_take(profile_id, watermark_scheme=None))

    def test_a_take_cannot_claim_both(self, engine: Engine) -> None:
        with session_scope(engine) as session:
            profile = make_profile()
            session.add(profile)
            session.flush()
            profile_id = profile.id

        with pytest.raises(IntegrityError), session_scope(engine) as session:
            session.add(
                make_take(
                    profile_id,
                    watermark_scheme="voxforge-ss-v1",
                    watermark_disabled_reason="user override",
                )
            )

    def test_an_explicitly_disabled_take_is_accepted(self, engine: Engine) -> None:
        with session_scope(engine) as session:
            profile = make_profile()
            session.add(profile)
            session.flush()
            session.add(
                make_take(
                    profile.id,
                    watermark_scheme=None,
                    watermark_disabled_reason="user confirmed at 2026-03-04T10:00Z",
                )
            )


class TestRelationships:
    def test_deleting_a_profile_removes_its_takes(self, engine: Engine) -> None:
        with session_scope(engine) as session:
            profile = make_profile()
            session.add(profile)
            session.flush()
            session.add(make_take(profile.id))

        with session_scope(engine) as session:
            session.delete(session.query(VoiceProfile).one())

        with session_scope(engine) as session:
            assert session.query(Take).count() == 0

    def test_a_take_cannot_reference_a_missing_profile(self, engine: Engine) -> None:
        with pytest.raises(IntegrityError), session_scope(engine) as session:
            session.add(make_take("does-not-exist"))

    def test_profile_names_are_unique(self, engine: Engine) -> None:
        with session_scope(engine) as session:
            session.add(make_profile(name="Narrator"))

        with pytest.raises(IntegrityError), session_scope(engine) as session:
            session.add(make_profile(name="Narrator"))


class TestModelInstall:
    def test_reference_count_cannot_go_negative(self, engine: Engine) -> None:
        """Spec section 4 wants safe eviction.

        A negative count means a release happened twice, and the next eviction
        pass would delete weights another profile still needs.
        """
        with pytest.raises(IntegrityError), session_scope(engine) as session:
            session.add(
                ModelInstall(
                    engine_id="piper",
                    model_key="en_US-lessac-medium",
                    content_hash="b" * 64,
                    path="/models/x.onnx",
                    size_bytes=1,
                    license="MIT",
                    ref_count=-1,
                )
            )

    def test_the_same_content_is_stored_once(self, engine: Engine) -> None:
        # Content addressing: two profiles naming the same weights share one
        # file, which is the whole point of hashing them.
        def install(key: str) -> ModelInstall:
            return ModelInstall(
                engine_id="piper",
                model_key=key,
                content_hash="c" * 64,
                path="/models/x.onnx",
                size_bytes=1,
                license="MIT",
            )

        with session_scope(engine) as session:
            session.add(install("a"))

        with pytest.raises(IntegrityError), session_scope(engine) as session:
            session.add(install("b"))
