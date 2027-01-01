"""Solar microgrid page (/energy): Open-Meteo forecast, signed decision log, recorded sessions.

Every number the page shows comes from the ESP32 (hardware/esp32-meter), the Open-Meteo forecast fetched here,
or a recorded session file. Decisions go to their own ML-DSA-65 signed ledger, runs/energy/ledger.jsonl, using
ledger.log.Ledger and the OpenSSL ML-DSA backend; the workspace ledgers are never touched. The energy signing
key lives in git-ignored keys/ (0600) and is generated on first use.
"""

import json
import re
import secrets
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime

from .config import REPO

CONFIG = REPO / "config" / "energy.json"
RUNS = REPO / "runs" / "energy"
LEDGER = RUNS / "ledger.jsonl"
KEYS = REPO / "keys"
PRIVATE_KEY, PUBLIC_KEY = KEYS / "energy_mldsa65.key", KEYS / "energy_mldsa65.pub.pem"
API = "https://api.open-meteo.com/v1/forecast"
NUM = ("solarV", "solarmA", "solarmW", "battV", "loadmA", "loadmW")
NUM_MAX = 1e7
TS_MAX = 2**32 - 1  # the device's millis() is a 32-bit counter
SESSION_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z")
# Session ids come from the browser's clock and the newest one is replayed, so one far in the future would hide every
# later recording. A day covers a clock that is off or set to the wrong time zone.
SESSION_AHEAD_S = 86400
KINDS = {"load_change", "plan"}
# Recorded-session limits. One reading a second at about 250 bytes is 7.2 MB for 8 h, so a file holds about 18 h.
# At a limit uploads are refused; recordings are never deleted or rotated here.
SESSION_MAX_BYTES = 16 << 20
SESSIONS_MAX_BYTES = 256 << 20
SESSIONS_MAX_FILES = 1000


class EnergyError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def config() -> dict:
    return json.loads(CONFIG.read_text())


def utc(t: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if t is None else t))


# ----- forecast -----
_fc_lock = threading.Lock()
_fc: dict = {}


def forecast() -> dict:
    cfg = config()
    v, f, a = cfg["venue"], cfg["forecast"], cfg["assumptions"]
    base = {"assumptions": a, "venue": v, "hours_requested": f["hours"]}
    if v.get("lat") is None or v.get("lon") is None:
        return {**base, "configured": False, "message": "Venue latitude/longitude are not set in config/energy.json; no forecast is fetched."}
    q = urllib.parse.urlencode({"latitude": v["lat"], "longitude": v["lon"], "hourly": "shortwave_radiation",
                                "forecast_days": 2, "timezone": "UTC"})
    url = f"{API}?{q}"
    with _fc_lock:
        if _fc.get("url") == url and time.time() - _fc["at"] < f["cache_s"]:
            return {**base, **_fc["data"], "cached": True, "cache_age_s": round(time.time() - _fc["at"])}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "atlas-energy/1.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = json.loads(r.read(1 << 20))
        except Exception as exc:  # noqa: BLE001 - reported to the page (with the assumptions), never a traceback
            return {**base, "configured": True, "error": f"Open-Meteo request failed: {str(exc)[:200]}", "source_url": url, "attempted_at": utc()}
        fetched = time.time()
        times, vals = raw.get("hourly", {}).get("time", []), raw.get("hourly", {}).get("shortwave_radiation", [])
        now_hour = utc(fetched)[:13]  # "YYYY-MM-DDTHH"
        rows = [{"time": t + ":00Z" if len(t) == 16 else t, "shortwave_wm2": x} for t, x in zip(times, vals) if t[:13] >= now_hour][: f["hours"]]
        known = [r["shortwave_wm2"] for r in rows if isinstance(r["shortwave_wm2"], (int, float))]
        data = {"configured": True, "source": f["source"], "source_url": url, "fetched_at": utc(fetched),
                "units": raw.get("hourly_units", {}).get("shortwave_radiation", "W/m²"), "hourly": rows,
                "sum_wh_m2": round(sum(known), 1) if known else None, "hours_with_data": len(known)}
        _fc.update(url=url, at=fetched, data=data)
        return {**base, **data, "cached": False, "cache_age_s": 0}


# ----- readings -----
def _number(x, lo: float = -NUM_MAX, hi: float = NUM_MAX) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and lo <= x <= hi  # NaN fails every comparison


def _text(x, code: str, name: str, keep: int | None = None) -> str:
    try:
        x = str(x)[:keep]
        x.encode()
    except (UnicodeEncodeError, RecursionError):  # half a surrogate pair; a deeply nested list
        raise EnergyError(422, code, f"{name} must be text that can be stored as UTF-8") from None
    return x


def clean_reading(r) -> dict:
    if not isinstance(r, dict):
        raise EnergyError(422, "bad_reading", "a reading must be a JSON object")
    out = {}
    for k in NUM:
        x = r.get(k)
        if x is not None and not _number(x):
            raise EnergyError(422, "bad_reading", f"{k} must be null or a number from -10000000 to 10000000")
        out[k] = x
    for k in ("critical", "flexible"):
        if not isinstance(r.get(k), bool):
            raise EnergyError(422, "bad_reading", f"{k} must be true or false")
        out[k] = r[k]
    ts = r.get("ts")
    if not _number(ts, 0, TS_MAX):
        raise EnergyError(422, "bad_reading", f"ts (device ms since boot) must be a number from 0 to {TS_MAX}")
    out["ts"] = ts
    out["reason"] = _text(r.get("reason", ""), "bad_reading", "reason", 200)
    if r.get("rx") is not None:  # laptop receive time (ISO 8601)
        out["rx"] = _text(r["rx"], "bad_reading", "rx", 40)
    return out


# ----- signed decision log -----
_sign_lock = threading.Lock()
_ledger = None
_last_sign = [0.0]


def _get_ledger():
    global _ledger
    if _ledger is None:
        from ledger.backend import BackendUnavailable, detect
        from ledger.log import Ledger
        try:
            backend = detect()
        except BackendUnavailable as exc:
            raise EnergyError(503, "no_mldsa", str(exc)) from None
        if not PRIVATE_KEY.exists() or not PUBLIC_KEY.exists():
            backend.generate(PRIVATE_KEY, PUBLIC_KEY)  # git-ignored keys/, 0600, never printed
        _ledger = Ledger(LEDGER, backend, PRIVATE_KEY, PUBLIC_KEY, REPO)
    return _ledger


def clean_forecast(fc: dict) -> dict:
    """The five fields a plan was based on, each null when absent."""
    out = {k: fc.get(k) for k in ("fetched_at", "source_url", "sum_wh_m2", "threshold_wh_m2", "hours_with_data")}
    for k, x in out.items():
        if x is None:
            continue
        if k in ("fetched_at", "source_url"):
            if not isinstance(x, str) or len(x) > 500:
                raise EnergyError(422, "bad_forecast", f"{k} must be null or text (max 500 characters)")
            _text(x, "bad_forecast", k)
        elif not _number(x):
            raise EnergyError(422, "bad_forecast", f"{k} must be null or a number from -10000000 to 10000000")
    return out


def decision(body: dict) -> dict:
    kind = body.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        raise EnergyError(422, "bad_kind", "kind must be load_change or plan")
    reason = _text(body.get("reason") or "", "bad_reason", "reason").strip()
    if not reason or len(reason) > 300:
        raise EnergyError(422, "bad_reason", "reason is required (max 300 characters)")
    payload = {"kind": kind, "reason": reason, "received_at": utc(),
               "reading": clean_reading(body["reading"]) if body.get("reading") is not None else None}
    if kind == "load_change":
        if body.get("load") not in ("critical", "flexible") or not isinstance(body.get("on"), bool):
            raise EnergyError(422, "bad_change", "load_change needs load (critical|flexible) and on (true|false)")
        if payload["reading"] is None:
            raise EnergyError(422, "bad_change", "load_change needs the reading that caused it")
        payload.update(load=body["load"], on=body["on"])
    else:
        if body.get("plan") not in ("hold_flexible_off", "allow_flexible"):
            raise EnergyError(422, "bad_plan", "plan must be hold_flexible_off or allow_flexible")
        payload["plan"] = body["plan"]
        fc = body.get("forecast")
        if isinstance(fc, dict):  # what the plan was based on (as fetched from /api/energy/forecast)
            payload["forecast"] = clean_forecast(fc)
    with _sign_lock:
        if time.time() - _last_sign[0] < 0.2:
            raise EnergyError(429, "too_fast", "decisions are limited to 5 per second")
        _last_sign[0] = time.time()
        led = _get_ledger()
        d = RUNS / "decisions"
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{secrets.token_hex(3)}.json"
        p.write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")
        entry = led.append(f"energy.{kind}", p)
    return {"entry": {k: entry[k] for k in ("index", "type", "payload_hash", "payload_ref", "prev_hash", "ts", "alg", "backend", "pubkey_fp")},
            "sig_prefix": entry["sig_mldsa"][:16], "payload": payload, "ledger": LEDGER.relative_to(REPO).as_posix()}


# ----- recorded sessions -----
_session_lock = threading.Lock()


def _write_all(fh, data: bytes) -> None:
    if fh.write(data) != len(data):
        raise OSError("short write")


def _append_session(f, data: bytes) -> None:
    """Append data to f within the limits, or raise and leave every recording as it was."""
    with _session_lock:  # check and write together, so parallel uploads cannot pass a limit
        RUNS.mkdir(parents=True, exist_ok=True)
        sizes = {p.name: p.stat().st_size for p in RUNS.glob("session-*.jsonl")}
        size, new = sizes.get(f.name, 0), f.name not in sizes
        if size + len(data) > SESSION_MAX_BYTES:
            raise EnergyError(507, "session_full", f"this session's recording is at its {SESSION_MAX_BYTES >> 20} MB limit; reconnect the device to start a new one")
        if sum(sizes.values()) + len(data) > SESSIONS_MAX_BYTES or (new and len(sizes) >= SESSIONS_MAX_FILES):
            raise EnergyError(507, "storage_full", f"recorded sessions are at their limit ({SESSIONS_MAX_BYTES >> 20} MB or {SESSIONS_MAX_FILES} files); "
                              "move old session files out of runs/energy to record more")
        try:
            with f.open("ab", buffering=0) as fh:
                try:
                    _write_all(fh, data)
                except OSError:
                    fh.truncate(size)
                    raise
        except OSError:
            if new:
                f.unlink(missing_ok=True)  # only the empty file this call just created
            raise EnergyError(507, "write_failed", "the readings could not be written; nothing was recorded from this upload") from None


def _is_session_id(sid: str) -> bool:
    """True for a real UTC date and time written as 20261121T101500Z."""
    if not SESSION_ID.fullmatch(sid):
        return False
    try:
        datetime.strptime(sid, "%Y%m%dT%H%M%SZ")
    except ValueError:
        return False
    return True


def _newest_allowed() -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(time.time() + SESSION_AHEAD_S))


def save_session(body: dict) -> dict:
    sid = str(body.get("session") or "")
    if not _is_session_id(sid):
        raise EnergyError(422, "bad_session", "session must be a real UTC date and time like 20261121T101500Z")
    if sid > _newest_allowed():
        raise EnergyError(422, "bad_session", "session is more than a day in the future; check this computer's clock")
    rows = body.get("readings")
    if not isinstance(rows, list) or not rows or len(rows) > 5000:
        raise EnergyError(422, "bad_readings", "readings must be a non-empty list (max 5000 per upload)")
    clean = [clean_reading(r) for r in rows]
    f = RUNS / f"session-{sid}.jsonl"
    # uploads are incremental: each call appends the new readings
    _append_session(f, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in clean).encode())
    return {"file": f.relative_to(REPO).as_posix(), "appended": len(clean)}


def _usable_readings(f, limit: int) -> list:
    """The last `limit` readings of a recording, oldest first. Bad lines are skipped here and stay in the file."""
    out = []
    for line in reversed(f.read_bytes().splitlines()):  # a file is at most SESSION_MAX_BYTES
        try:
            out.append(clean_reading(json.loads(line.decode())))
        except (ValueError, RecursionError, EnergyError):  # ValueError includes invalid JSON and invalid UTF-8
            continue
        if len(out) == limit:
            break
    return out[::-1]


def latest_session(limit: int = 20000) -> dict:
    """The newest recording that has a usable reading. Recordings are only read, never changed."""
    names = {f.stem.removeprefix("session-"): f for f in RUNS.glob("session-*.jsonl")}
    newest = _newest_allowed()
    # a future date already on disk is tried last, so it cannot hide the others
    for sid in sorted(filter(_is_session_id, names), key=lambda s: (s <= newest, s), reverse=True):
        f = names[sid]
        try:
            readings = _usable_readings(f, limit)
        except OSError:
            continue
        if readings:
            return {"available": True, "file": f.relative_to(REPO).as_posix(), "session": sid,
                    "recorded_at": f"{sid[0:4]}-{sid[4:6]}-{sid[6:8]}T{sid[9:11]}:{sid[11:13]}:{sid[13:15]}Z", "readings": readings}
    return {"available": False, "message": "No recorded session with usable readings." if names else "No recorded session yet."}
