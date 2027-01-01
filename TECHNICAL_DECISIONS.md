# Technical decisions: q-shield-atlas

Decisions with evidence in the repository. `CLAUDE.md` holds the full rules and wins if the two differ. Record a new one when reversing it would be expensive.

| Date | Decision | Why | Evidence |
|---|---|---|---|
| 2026-10-28 | The full schedule uses a MILP on local QpiAI Opt | Proves optimality with capacity and dependencies modelled. QAOA here is capped at 16 variables | `README.md` (Optimizer comparison), `config/solvers.json` |
| 2026-10-28 | Local solves record `job_id: null` with a reason | Local solves issue no job ID, and results are never invented | `CLAUDE.md` (Locked decisions) |
| 2026-10-28 | Paid jobs are opt-in, logged and capped at 10 per UTC day; the QPU `QpiAI-Indus-1` is refused | Controls credits and prevents an accidental hardware run | `schedule/platform_guard.py`, `config/qaoa.json` |
| 2026-10-28 | The ledger signs with ML-DSA-65 through the OpenSSL CLI, with no classical fallback | A classical signature would undercut the evidence | `ledger/backend.py` |
| 2026-10-28 | No key recovery, factoring or decryption | Exposure is shown from handshake evidence only | `CLAUDE.md` (Honesty rules) |
| 2026-10-28 | Strict lab mode is TLS 1.3 only | With TLS 1.2 allowed, a client can fall back to classical FFDHE | `config/lab.json` |
| 2026-10-28 | `atlas_web` supersedes `site/`, which stays untouched | One login-protected app that runs the pipeline | `CLAUDE.md` (atlas_web) |
| 2026-10-29 | One stage list feeds the script, runner, API and UI | Keeps their order and names the same | `contracts/stages.json`, `contracts/stages.py` |
| 2026-10-30 | Recorded IBM `ibm_fez` results are imported offline | Reproducible without IBM access or new jobs | `qaoa/ibm_import.py`, `data/real_ibm_qaoa/` |
| not dated | Standard-library server and plain ES modules, no build step | The reason is not recorded | `atlas_web/server.py`, `atlas_web/package.json` |

## Template
- **Date and status:** proposed, accepted or replaced
- **Decision:**
- **Why:** evidence and constraints
- **Alternatives rejected:**
- **Consequences and what would change our mind:**
