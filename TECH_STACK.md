# Tech stack: q-shield-atlas

Checked on 2026-12-31 against `requirements.txt`, `environment.yml`, `pyproject.toml`, `atlas_web/package.json` and the imports. Versions live in those files.

- **Language:** Python 3.12 in the conda env `pqc`. `run_demo.sh` refuses other versions.
- **Python packages used:** cryptography, jsonschema, numpy, scipy, psutil, rich, qpiai-opt, qpiai-quantum, pytest. truststore is optional at run time but pinned.
- **Not used directly:** cvxpy, pandas and liboqs-python appear only in `requirements-lock.txt`. qiskit is needed only for the IBM path (`qaoa/ibm_run.py`) and is not in `requirements.txt`.
- **Cryptography:** OpenSSL 3.6.5 CLI for ML-KEM, ML-DSA and lab TLS. Path in `config/lab.json`.
- **Web server:** Python standard library (`ThreadingHTTPServer`, SQLite). No web framework.
- **Front end:** plain ES modules and CSS, with vendored three.js 0.170.0. No npm dependencies, bundler or TypeScript.
- **Hosting:** none. It runs on the local machine, and `python -m atlas_web export` writes a static snapshot.
- **CI:** none (no `.github/` folder).

## Commands
| Task | Command | Note |
|---|---|---|
| Set up | `conda env create -f environment.yml && conda activate pqc` | |
| Python tests | `python -m pytest` | writes `out/pytest-junit.xml`; solver tests skip without the QpiAI Opt key |
| Front-end tests | `node --test atlas_web/jstests/*.test.mjs` | some need a generated `out/results.json` |
| Browser check | `python tools/route_check.py` | needs Chrome |
| Stage list in sync | `python -m contracts.stages --check-js` | |
| Lint | `ruff check .` | not configured by the project; reports existing findings |
| Regenerate the demo | `./run_demo.sh --no-open` | needs the QpiAI Opt key; appends signed runs |
| Web app | `./run.sh`, or `python -m atlas_web --port 8000` | create a user first |
| Build, type check | none | |

## Environment variables (names only)
- Keys: `QPIAI_OPT_API_KEY`, `QCLOUD_API_KEY`, `IBM_QUANTUM_TOKEN`
- Behaviour: `QSHIELD_OPENSSL`, `QSHIELD_FORBID_PLATFORM`, `QSHIELD_QPIAI_LOG`, `ATLAS_WEB_DATA`, `PYTHON`
- Tests and tools: `ATLAS_WEB_NET_TESTS`, `CHROME`
- Set by the web runner for its own steps: `QSHIELD_UI_WORKSPACE`, `QSHIELD_UI_RUN_ID`
