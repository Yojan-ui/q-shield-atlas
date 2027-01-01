# Known issues: q-shield-atlas

Security findings do not belong here while they are unfixed, because the repository is public.

| Issue | Where | Effect | Workaround or next step |
|---|---|---|---|
| Some tests need generated files that git ignores | `atlas_web/jstests/graph.test.mjs`, `guided.test.mjs`, `pillars.test.mjs`; `tests/test_atlas_web_move.py`, `test_quantum_api.py`, `test_review.py` and others | They fail instead of skipping when `out/` is empty, as in a fresh clone | Run `./run_demo.sh --no-open` first (needs the QpiAI Opt key) |
| The `demo` workspace is empty without `out/` | `atlas_web/workspaces.py`, `demo()` | The landing page has no recorded results to show | Same as above |
| The README test counts assume a key and generated output | `README.md`, Testing | A fresh clone gets different counts | Generate `out/` before comparing |
| The OpenSSL path is machine-specific | `config/lab.json` | Other machines fall back to a search | Set `QSHIELD_OPENSSL` |
| The IBM path needs qiskit, which is not pinned | `qaoa/ibm_run.py`, `requirements.txt` | `tests/test_qaoa_ibm.py` is skipped | Install it separately when needed |
| No CI | no `.github/` folder | Tests run only by hand | Run them before each commit |
| Lint is not configured | `pyproject.toml` | `ruff check .` reports 39 findings, mostly unused imports and short names | Agree on rules before fixing |
| An empty `q-shield-atlas/` folder is tracked as a submodule link without a `.gitmodules` file | repository root, link to commit `c1d11ab` | `git submodule` commands fail, and the folder stays empty in a clone | Probably added by accident. Ask the user before removing it |
