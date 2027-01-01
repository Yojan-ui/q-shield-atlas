# Architecture: q-shield-atlas

A chain of Python command-line modules scans source code, plans the migration, tests it on local TLS services and signs each run. The modules exchange only JSON files that `contracts/` validates, ending in `out/results.json`. A standard-library web server (`atlas_web/`) runs the same modules as subprocesses per workspace and shows the results.

This is the short map. Detail: `docs/ARCHITECTURE.md`, `docs/BACKEND.md`, `docs/API.md`, `docs/QUANTUM.md`, `docs/REFERENCE.md`.

## Parts
| Part | Path | Responsibility | Talks to |
|---|---|---|---|
| Contracts | `contracts/` | JSON schemas, stage list (`stages.json`), assembly of `results.json` | every module |
| Detect | `detect/` | Static scan with file:line evidence, live TLS probe, drift | OpenSSL CLI |
| Schedule | `schedule/`, `solvers/` | Weekly plan (MILP), FCFS and greedy baselines, paid-job guard | QpiAI Opt |
| Capture | `capture/` | Lab TLS services on 127.0.0.1, handshake evidence | OpenSSL CLI |
| Gates | `gates/` | Per-wave checks and rollback | `capture/` |
| QAOA | `qaoa/` | Cross-check against the exact optimum; recorded IBM run import | QpiAI SDK, optional cloud |
| Ledger | `ledger/` | ML-DSA-65 signatures, hash chain, Merkle root | OpenSSL CLI |
| Benchmark | `bench/` | Same instances across solvers | `solvers/`, `qaoa/` |
| Report | `atlas/` | Offline HTML report, terminal summary, server for `site/` | `out/`, `ledger/` |
| Web server | `atlas_web/*.py` | Login, JSON API, server-sent events, pipeline runner | all modules, SQLite |
| Web front end | `atlas_web/static/` | ES modules without a build step; routes in `js/routes.js`, pages in `js/views/`, 3D in `js/engine/` and `js/scenes/` | the JSON API |
| Earlier front ends | `viz/`, `site/` | Kept as they are. `viz/vendor/` also supplies three.js to `atlas_web`, which serves `viz/data.js` and `viz/render2d.js` too | `results.json` |
| Tools | `tools/` | Route and UI checks, seeding, bank scan, CSV export | headless Chrome, network |

## Main data flow
1. `detect` writes `out/inventory.json`; `ledger ingest --only detect.run` signs that evidence first.
2. `schedule` writes `out/schedule.json`.
3. `capture`, then `gates`, record handshakes and wave results.
4. `qaoa` cross-checks one week of the plan.
5. `ledger ingest` and `ledger verify` sign and check every run in `runs/<run_id>/`.
6. `contracts.assemble` writes `out/results.json`; `atlas report` writes and signs `out/report.html`.

`contracts/stages.json` holds this order for `run_demo.sh`, `atlas_web/runner.py`, the API and the UI.

## Boundaries
- **Authentication and authorisation:** `atlas_web/auth.py` (scrypt passwords, hashed session tokens, login rate limit) and `need(role)` in `atlas_web/server.py`. Writes need a CSRF token. Results, ledger, report and scene of `demo` are public.
- **Data ownership:** `atlas_web/data/atlas.db` (SQLite) holds users, sessions, workspaces and runs. Each workspace owns its files and signing key. One pipeline run at a time.
- **External services:** QpiAI Opt (local solves check the key online), QpiAI QCloud and IBM Quantum (both opt-in), public git hosts for clones, and user-authorised or preset TLS endpoints for probes.
- **Untrusted input:** `atlas_web/intake.py` handles `.zip` uploads and clones. That code is read by the scanner, never executed.

## Conventions worth keeping
- Every displayed number comes from a logged run. Missing data shows "not yet run".
- Paid jobs pass through `schedule/platform_guard.py`.
- The server binds 127.0.0.1 by default and serves only allowlisted files.
- After editing `contracts/stages.json`, run `python -m contracts.stages --write-js`.
