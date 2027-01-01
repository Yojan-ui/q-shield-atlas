# Development status: q-shield-atlas

Updated 2027-01-01. Keep it short, and delete finished detail because git history has it.

- **Working:** all pipeline stages and the web app, according to `CLAUDE.md` (Progress) and the README. Tags: `v1.0-hackathon`, `v1.1-hackathon`, `v2.0-demo`.
- **Newest:** a solar microgrid page at `/energy`: `atlas_web/energy.py`, its view, scene and stylesheet, `config/energy.json`, ESP32 firmware in `hardware/`, and small edits to `atlas_web/server.py`, `routes.js`, `world.js` and the router test. Tests: `tests/test_atlas_web_energy.py`, `tests/test_atlas_web_energy_data.py` and `atlas_web/jstests/energy.test.mjs`. Reads are public; writes need the operator role and a CSRF token. It is not in `docs/API.md` yet. The same change made request handling stricter on every route (sign-in checked per request, strict body lengths); tests in `tests/test_atlas_web_http.py`.
- **Next:** unknown. The repository has no roadmap or TODO list.
- **Blocked:** QpiAI Opt platform jobs (no storage quota) and QCloud jobs (no active subscription). Both stay disabled in `config/atlas_web.json`. `CLAUDE.md` says not to retry until the user says the account is fixed.

## Last test run (2026-12-31)
Run in a temporary copy of the working folder, without API keys and without a generated `out/`.

| Check | Result |
|---|---|
| `python -m pytest` | 882 passed, 11 failed, 31 skipped. The failures need generated `out/` files, see `KNOWN_ISSUES.md` |
| `node --test atlas_web/jstests/*.test.mjs` | 52 passed, 3 failed, 3 skipped. The failures need `out/results.json` |
| `python -m contracts.stages --check-js` | passed |
| `ruff check .` | 39 findings with default rules (earlier the same day, before the last server fixes) |

Not run: `./run_demo.sh`, `tools/route_check.py`, and the solver tests that need a key.
