# Project context: q-shield-atlas

> This repository is public. Write only what the code and README already show, and never copy facts from here into another project.

- **Purpose:** find quantum-vulnerable cryptography (RSA, ECC, DH) in a system, plan its migration in weekly waves, test each wave on real TLS 1.3 lab services, and sign the evidence. Hackathon project, Post-Quantum Cryptography track, PQC-01 (`README.md`).
- **Users and their problem:** the web app has three roles, viewer, operator and admin (`atlas_web/auth.py`). Operators scan a repository or `.zip`, run the pipeline and sign reviews. The README's problem is "harvest now, decrypt later": systems depend on each other and teams have limited weekly capacity, so migration order matters.
- **Current goal and measure of success:** the definition of done in `CLAUDE.md`: pytest green, `./run_demo.sh` regenerates `results.json`, and every assumption is stated.
- **Out of scope:** key recovery, factoring or decryption; any claim of quantum advantage; changing real external systems (plans for real endpoints are simulations).

## Vocabulary
| Term | Meaning here |
|---|---|
| Proof Chain | UI name of the signed ledger. Code and API say `ledger` |
| Workspace | One scanned system: `atlas_web/data/workspaces/<id>/{src,out,runs,config,keys}` |
| `demo` workspace | The repository's own `out/` and `runs/`, read-only in the web app |
| Wave | The assets migrated in one week of the plan |
| Gate | A per-wave check: PQ handshake, downgrade refused, compatibility, rollback |
| HNDL-exposed | A recorded session that relied on classical key exchange. Never means "decrypted" |
| Link cutover selection | The one-week subproblem given to QAOA (at most 16 variables) |
| Exposure | Weighted years for which data outlives a Q-day scenario (2030, 2032, 2035) |
| THE LATTICE | The persistent three.js world behind the web app |
| Drift | A live handshake that differs from the static configuration |

## Confidential
- API keys (`.env.sh`), signing keys (`keys/`), the user database and workspaces (`atlas_web/data/`). All are git-ignored.
- Source code that a user uploads or clones into a workspace.
- Unfixed security findings: report them to the owner, not in these files.

## Open questions
- No license file exists (`README.md`, License). Which license applies?
- Is the project still a hackathon submission, or is it being developed further? The code does not say.
- Is the solar microgrid page meant to be part of this product? See `DEVELOPMENT_STATUS.md`.
