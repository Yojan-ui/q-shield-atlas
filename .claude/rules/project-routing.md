## About this project
Q-Shield Atlas finds quantum-vulnerable cryptography in a system, plans its migration, tests each wave on local TLS services and signs the evidence. Operators use it through a login-protected web app on 127.0.0.1. It began as a hackathon project.

- Stack: Python 3.12 (conda env `pqc`), OpenSSL 3.6.5 CLI, QpiAI SDKs, standard-library web server with SQLite, plain ES modules with three.js.
- Commands: `python -m pytest`; `node --test atlas_web/jstests/*.test.mjs`; `python -m contracts.stages --check-js`. Details in `TECH_STACK.md`.

`CLAUDE.md` holds the working rules and wins over this file. The global organisation in `~/.claude` supplies the specialists and Skills.

## Agent routing for this project
Delegate automatically. The user never needs to name an agent. Choose the fewest that fit, and combine rows when a request spans them.

| Work or folder | Specialists |
|---|---|
| Pages, components, 3D: `atlas_web/static/` | `frontend-architect`; add `ui-ux-design-specialist` when look or flow changes |
| API, runner, workspaces: `atlas_web/*.py`; schemas: `contracts/` | `backend-architect` |
| Login, roles, CSRF, uploads, clones, probes: `atlas_web/auth.py`, `atlas_web/server.py`, `atlas_web/intake.py` | `backend-architect`, `application-security-architect` |
| Signing and proofs: `ledger/` | `pqc-research-specialist`, `application-security-architect` |
| TLS lab, probes, gates: `capture/`, `gates/`, `detect/live_probe.py` | `pqc-research-specialist` |
| Detection rules and inventory: `detect/` | `pqc-research-specialist`, `backend-architect` when the data shape changes |
| MILP, exposure model, baselines: `schedule/`, `solvers/` | `mathematical-modelling-researcher` |
| QUBO, circuits, simulators: `qaoa/` | `mathematical-modelling-researcher` with the `quantum-research` skill |
| Benchmarks and sensitivity: `bench/`, `schedule/sensitivity.py` | `experimental-design-specialist` |
| Q-day scenarios and harvest-now-decrypt-later claims | `quantum-cybersecurity-researcher` |
| Datasets and exports: `data/`, `tools/export_csv.py`, `tools/scan_banks.py` | `data-science-researcher` |
| Results, claims or numbers in the README, UI or report | `research-validation-specialist` |
| Tests: `tests/`, `atlas_web/jstests/`, `tools/route_check.py` | `software-quality-engineer` |
| Independent security review | `cybersecurity-researcher` |
| Demo and pitch: `DEMO.md`, `PRESENT.md` | `hackathon-strategist` |
| Whole-app or architecture review | `startup-cto` |

No row here is finance: `schedule/` is an optimisation model, and the bank data is TLS handshakes.
Two or more specialists, or a significant feature: load the `orchestrate` skill first.

## Put these limits in every brief
- Read the honesty rules and platform guardrails in `CLAUDE.md` before changing results, solvers or QpiAI calls.
- Set `QSHIELD_FORBID_PLATFORM=1`. Never pass `--platform`, `--qcloud`, `--ibm` or `--allow-more` without the user's approval.
- Do not regenerate or append to the repository's `out/`, `runs/` or `keys/` to try something. Use a workspace or a temporary copy.
- `viz/vendor/`, `viz/data.js` and `viz/render2d.js` are shared with `atlas_web`, so check both after a change.
- The front-end size budget in `tests/test_atlas_web_frontend.py` has about 3.5 KB left (516 KB limit): check it before adding JS or CSS.

## Context files
Read one only when the task needs it. Update it in the same change when a fact in it stops being true.

- `PROJECT_CONTEXT.md`: product, users, vocabulary, what is confidential
- `ARCHITECTURE.md`: short map; `docs/ARCHITECTURE.md` and `docs/API.md` have the detail
- `TECH_STACK.md`: versions, services, commands
- `TECHNICAL_DECISIONS.md`: choices made and why
- `DEVELOPMENT_STATUS.md`: done, in progress, next
- `KNOWN_ISSUES.md`: known problems and workarounds

## Rules
- Inspect the existing code before changing it. Preserve behaviour and architecture unless a decision here says otherwise.
- Before calling a significant change finished, run the Python and front-end tests, and report anything not run. The project has no type check.
- Never print secrets or edit `.env` files. Deploying, publishing, pushing and deleting need the user's approval.
- The repository is public: keep unfixed security findings, keys and personal details out of these files.
