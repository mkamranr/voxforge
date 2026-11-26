# `tests`

Cross-cutting tests. Tests for a single package live beside it — see
`services/*/tests` and `apps/web/tests`.

| Directory | Contents | State |
|---|---|---|
| `unit/` | Environment invariants (venv, interpreter, no torch); the compose boundary | M0, M5 |
| `integration/` | Full pipeline on a 30-second fixture, resume-after-kill, offline | M4/M6 |
| `integration/test_containers.py` | The compose stack for real. Opt-in: `VOXFORGE_DOCKER_TESTS=1`, Linux + Docker | M5 |
| `e2e/` | Playwright: first run, clone, dub, dictation | M1 onward |
| `fixtures/` | Small, license-cleared assets | — |

Fixtures are capped at 1 MB by `scripts/check-file-size.sh` (spec rule 9). Audio
and video extensions are gitignored by default, so a legitimate fixture must be
force-added — which makes adding one a deliberate act with a license question
attached.
