"""Promises the catalog makes about itself, held as it grows.

Each of these broke silently the last time something like it was added by
hand: a translation pair nothing can speak, a voice the manifest does not
admit to, an entry with no licence.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from voxforge_core.models.catalog import CATALOG, ModelSpec, models_for_engine

REPO = Path(__file__).resolve().parents[3]


def _primary(tag: str) -> str:
    return tag.replace("_", "-").split("-")[0].lower()


def _voice_languages() -> set[str]:
    return {_primary(t) for s in models_for_engine("piper") for t in s.languages}


def test_every_language_translated_into_can_also_be_spoken() -> None:
    """A dub into a language no voice speaks could only ever be subtitles."""
    targets = {spec.languages[1] for spec in models_for_engine("opusmt")}
    assert targets <= _voice_languages()


def test_the_piper_manifest_claims_exactly_the_catalog_s_languages() -> None:
    manifest = yaml.safe_load(
        (REPO / "services/engines/piper/manifest.yaml").read_text(encoding="utf-8")
    )
    assert set(manifest["languages"]) == _voice_languages()


@pytest.mark.parametrize("spec", CATALOG, ids=lambda s: f"{s.engine_id}/{s.key}")
def test_every_entry_is_pinned_and_licensed(spec: ModelSpec) -> None:
    assert spec.license.strip()
    for file in spec.files:
        assert len(file.sha256) == 64
        assert int(file.sha256, 16) >= 0
        assert file.size_bytes > 0
        assert file.url.startswith("https://")


def test_keys_are_unique_within_an_engine() -> None:
    pairs = [(spec.engine_id, spec.key) for spec in CATALOG]
    assert len(pairs) == len(set(pairs))
