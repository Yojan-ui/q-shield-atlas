"""Energy page data rules: uploads refuse numbers, text and session ids that would break the replay, and the replay
survives bad records already on disk without changing any file. Everything is written to a temp folder."""

import json
import time

import pytest

from atlas_web import energy

from .test_atlas_web_energy import READING, SID, client, origin, server, store, written  # noqa: F401 - fixtures (store is autouse)

NAN, INF = float("nan"), float("inf")
HUGE = 10**400  # an int too large for a float
LONE = "\ud800"  # half a surrogate pair: valid in JSON, cannot be stored as UTF-8
NUMBERS = [*energy.NUM, "ts"]
FORECAST = {"fetched_at": "2026-11-21T10:00:00Z", "source_url": "https://api.open-meteo.com/v1/forecast?latitude=1", "sum_wh_m2": 900.5,
            "threshold_wh_m2": 1500, "hours_with_data": 12}
PLAN = {"kind": "plan", "plan": "hold_flexible_off", "reason": "little sun"}
CHANGE = {"kind": "load_change", "load": "flexible", "on": False, "reason": "battery below 3.5 V", "reading": READING}


def strict(obj):
    """What a browser's JSON.parse would get: fails on NaN, Infinity and text that is not UTF-8."""
    return json.loads(json.dumps(obj, ensure_ascii=False, allow_nan=False).encode())


def record(sid=SID, readings=(READING,)):
    return energy.save_session({"session": sid, "readings": list(readings)})


def refused(code, call, *args):
    with pytest.raises(energy.EnergyError) as e:
        call(*args)
    assert (e.value.status, e.value.code) == (422, code)
    strict(e.value.message)
    assert written(energy.REPO) == []
    return e.value.message


def stamp(offset_s):
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(time.time() + offset_s))


# ----- uploads: numbers -----
@pytest.mark.parametrize("bad", [NAN, INF, -INF, HUGE, -HUGE, 1e300, True, "5", [1]], ids=lambda x: repr(x)[:8])
@pytest.mark.parametrize("field", NUMBERS)
def test_bad_numbers_are_refused(field, bad):
    reading = READING | {field: bad}
    assert field in refused("bad_reading", record, SID, [READING, reading])  # one bad reading refuses the whole upload
    refused("bad_reading", energy.decision, CHANGE | {"reading": reading})
    refused("bad_reading", energy.decision, PLAN | {"reading": reading})


@pytest.mark.parametrize("bad", [-1, 2**32, None])
def test_ts_outside_the_device_clock_is_refused(bad):
    refused("bad_reading", record, SID, [READING | {"ts": bad}])


def test_numbers_at_the_limits_are_stored_unchanged():
    rows = [READING | {"ts": ts} for ts in (0, 0.5, 2**32 - 1, 0)]  # the device clock wraps
    rows += [READING | dict.fromkeys(energy.NUM, x) for x in (1e7, -1e7, 10_000_000, 0, -0.0, None)]
    record(readings=rows)
    assert repr(energy.latest_session()["readings"]) == repr([energy.clean_reading(r) for r in rows])
    assert energy.latest_session()["readings"] == rows


@pytest.mark.parametrize("bad", [NAN, INF, -INF, HUGE, 1e300, True, "5", {"x": NAN}], ids=lambda x: repr(x)[:8])
@pytest.mark.parametrize("field", ["sum_wh_m2", "threshold_wh_m2", "hours_with_data"])
def test_bad_forecast_numbers_are_refused(field, bad):
    assert field in refused("bad_forecast", energy.decision, PLAN | {"forecast": FORECAST | {field: bad}})


@pytest.mark.parametrize("bad", [LONE, NAN, 5, [NAN], {"x": 1}, "x" * 501], ids=lambda x: ascii(x)[:8])
@pytest.mark.parametrize("field", ["fetched_at", "source_url"])
def test_bad_forecast_text_is_refused(field, bad):
    assert field in refused("bad_forecast", energy.decision, PLAN | {"forecast": FORECAST | {field: bad}})


# ----- uploads: text -----
def nested(depth):
    x = []
    for _ in range(depth):
        x = [x]
    return x


@pytest.mark.parametrize("bad", [LONE, "ok \udfff ok", nested(200_000)], ids=["high", "low", "nested"])
def test_text_that_cannot_be_stored_is_refused(bad):
    for field in ("reason", "rx"):
        refused("bad_reading", record, SID, [READING | {field: bad}])
        refused("bad_reading", energy.decision, CHANGE | {"reading": READING | {field: bad}})
    refused("bad_reason", energy.decision, PLAN | {"reason": bad})


def test_other_text_is_stored_unchanged():
    rows = [READING | {"reason": s} for s in ("", "m² ≥ \U0001f50b", "\x00\n\u2028\ufffd", "x" * 200)]
    record(readings=[*rows, READING | {"reason": "y" * 200 + LONE}])  # long text is cut to 200 characters first, as before
    assert energy.latest_session()["readings"] == [*rows, READING | {"reason": "y" * 200}]


# ----- uploads: decisions -----
@pytest.mark.parametrize("bad", [[], {}, None, 1, NAN, "other"], ids=repr)
def test_bad_kind_is_refused(bad):
    refused("bad_kind", energy.decision, PLAN | {"kind": bad})


@pytest.mark.parametrize("body", [PLAN | {"forecast": FORECAST, "reading": READING}, PLAN | {"forecast": dict.fromkeys(FORECAST), "reading": None},
                                  PLAN | {"forecast": {}}, PLAN, CHANGE], ids=["full", "nulls", "empty", "none", "change"])
def test_valid_decisions_are_signed_as_before(body):
    r = energy.decision(body)
    want = {"kind": body["kind"], "reason": body["reason"], "received_at": r["payload"]["received_at"], "reading": body.get("reading")}
    if body is CHANGE:
        want |= {"load": "flexible", "on": False}
    else:
        want["plan"] = "hold_flexible_off"
        if "forecast" in body:
            want["forecast"] = dict.fromkeys(FORECAST) | body["forecast"]
    assert r["payload"] == want == json.loads((energy.REPO / r["entry"]["payload_ref"]).read_text(encoding="utf-8"))


# ----- uploads: session ids -----
@pytest.mark.parametrize("bad", ["99999999T999999Z", "20260230T101500Z", "20261121T240000Z", "20261121T101560Z", "00000101T000000Z", SID + "\n",
                                 "٢٠٢٦١١٢١T١٠١٥٠٠Z", "２０２６1121T101500Z", "../" + SID, SID.lower(), "", None, 20261121, [SID]], ids=ascii)
def test_impossible_session_ids_are_refused(bad):
    refused("bad_session", record, bad)


def test_session_ids_from_the_future_are_refused_beyond_a_day():
    refused("bad_session", record, "99991231T235959Z")
    refused("bad_session", record, stamp(86400 + 60))
    record(stamp(86400 - 60))  # a clock set to the wrong time zone is still accepted
    record(stamp(0))
    record("19700101T000003Z")  # a laptop that lost its clock can still record


# ----- replay -----
GOOD = json.dumps(READING).encode()
BAD_LINES = {
    "nan": json.dumps(READING | {"solarV": NAN}).encode(),
    "infinity": json.dumps(READING | {"ts": INF}).encode(),
    "1e999": GOOD.replace(b'"ts": 1000', b'"ts": 1e999'),
    "huge": GOOD.replace(b'"ts": 1000', b'"ts": 1' + b"0" * 400),
    "too many digits": GOOD.replace(b'"ts": 1000', b'"ts": 1' + b"0" * 5000),
    "wrong type": json.dumps(READING | {"battV": "3.9"}).encode(),
    "missing field": b'{"ts": 1}',
    "surrogate": json.dumps(READING | {"reason": LONE}).encode(),
    "not utf-8": GOOD.replace(b'"ok"', b'"\xff\xfe"'),
    "encoded surrogate": GOOD.replace(b'"ok"', b'"\xed\xa0\x80"'),
    "utf-16": json.dumps(READING).encode("utf-16"),
    "list": b"[1, 2]",
    "null": b"null",
    "number": b"NaN",
    "torn": GOOD[:40],
    "deep": b"[" * 200_000,
    "empty": b"",
}


def on_disk(sid, *lines):
    energy.RUNS.mkdir(parents=True, exist_ok=True)
    f = energy.RUNS / f"session-{sid}.jsonl"
    f.write_bytes(b"".join(x + b"\n" for x in lines))
    return f


def snapshot():
    return {p.name: (p.stat().st_mtime_ns, p.stat().st_ino, p.read_bytes() if p.is_file() else None) for p in energy.RUNS.iterdir()}


def replay(**kw):
    before = snapshot()
    out = strict(energy.latest_session(**kw))
    assert snapshot() == before
    return out


@pytest.mark.parametrize("bad", list(BAD_LINES))
def test_bad_lines_are_skipped(bad):
    on_disk(SID, BAD_LINES[bad], GOOD, BAD_LINES[bad], GOOD, BAD_LINES[bad])
    assert replay()["readings"] == [READING, READING]


@pytest.mark.parametrize("bad", list(BAD_LINES))
def test_a_recording_without_usable_readings_falls_back_to_an_older_one(bad):
    on_disk("20261120T101500Z", GOOD)
    on_disk(SID, BAD_LINES[bad])
    on_disk("20261122T101500Z")
    out = replay()
    assert (out["session"], out["recorded_at"], out["readings"]) == ("20261120T101500Z", "2026-11-20T10:15:00Z", [READING])


def test_the_limit_counts_usable_readings():
    rows = [json.dumps(READING | {"ts": i}).encode() for i in range(5)]
    on_disk(SID, *rows, *[BAD_LINES["nan"]] * 10)
    assert [r["ts"] for r in replay(limit=3)["readings"]] == [2, 3, 4]


@pytest.mark.parametrize("name", ["99999999T999999Z", "20260230T101500Z", "٢٠٢٧١١٢١T١٠١٥٠٠Z", "20261122T101500Z\n", "zzz", "99991231T235959Z"], ids=ascii)
def test_a_bad_file_name_does_not_stay_the_latest(name):
    on_disk(name, GOOD)
    on_disk(SID, GOOD)
    assert replay()["session"] == SID


def test_only_bad_recordings_means_none_available():
    on_disk("99999999T999999Z", GOOD)
    on_disk(SID, BAD_LINES["nan"])
    assert replay()["available"] is False


def test_an_existing_future_recording_is_still_offered_when_it_is_the_only_one():
    on_disk("99991231T235959Z", GOOD)
    assert replay()["session"] == "99991231T235959Z"


def test_an_unreadable_recording_is_skipped():
    on_disk(SID, GOOD)
    (energy.RUNS / "session-20261122T101500Z.jsonl").mkdir()
    assert replay()["session"] == SID


def test_a_valid_recording_replays_exactly_as_stored():
    record(readings=[READING | {"ts": i, "solarV": i / 7, "battV": None, "reason": "m² ≥ x"} for i in range(50)])
    f = energy.RUNS / f"session-{SID}.jsonl"
    assert energy.latest_session() == {"available": True, "file": f"runs/energy/session-{SID}.jsonl", "session": SID, "recorded_at": "2026-11-21T10:15:00Z",
                                       "readings": [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]}


# ----- over HTTP -----
@pytest.mark.parametrize("path,body,code", [
    ("/api/energy/session", json.dumps({"session": SID, "readings": [READING]}).replace('"ts": 1000', '"ts": 1e999'), "bad_reading"),
    ("/api/energy/session", json.dumps({"session": SID, "readings": [READING | {"reason": LONE}]}), "bad_reading"),
    ("/api/energy/session", json.dumps({"session": "99999999T999999Z", "readings": [READING]}), "bad_session"),
    ("/api/energy/decision", json.dumps(PLAN | {"kind": []}), "bad_kind"),
    ("/api/energy/decision", json.dumps(PLAN | {"forecast": FORECAST}).replace("900.5", "1e999"), "bad_forecast"),
], ids=["infinite ts", "surrogate", "date", "kind", "forecast"])
def test_refusals_over_http(server, path, body, code):  # noqa: F811
    r = client(server, "ops").post(path, body.encode(), headers=origin(server) | {"Content-Type": "application/json"})
    assert (r[0], r[1].get("error", {}).get("code")) == (422, code), r
    assert written(energy.REPO) == []


def test_replay_over_http_is_strict_json(server):  # noqa: F811
    on_disk("99999999T999999Z", GOOD)
    on_disk(SID, *BAD_LINES.values(), GOOD)
    r, payload = client(server).request("GET", "/api/energy/session", raw=True)

    def fail(name):
        raise AssertionError(f"{name} is not JSON")

    assert r.status == 200 and json.loads(payload, parse_constant=fail)["readings"] == [READING]
