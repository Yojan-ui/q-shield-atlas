"""Energy page API: reads are public, writes need an operator session plus the CSRF token, and recorded sessions
have fixed storage limits. Runs, ledger, keys and config all live in a temp folder; the repo's are never touched."""

import http.client
import json
import sys
import threading

import pytest

from atlas_web import energy

from .atlas_web_helpers import PASSWORD, Client, start_server

READING = {"ts": 1000, "solarV": 5.1, "solarmA": 120.0, "solarmW": 612.0, "battV": 3.9, "loadmA": 80.0, "loadmW": 312.0,
           "critical": True, "flexible": False, "reason": "ok", "rx": "2026-11-21T10:15:00.000Z"}
SID = "20261121T101500Z"
WRITES = {"/api/energy/decision": {"kind": "plan", "plan": "hold_flexible_off", "reason": "little sun"},
          "/api/energy/session": {"session": SID, "readings": [READING]}}
each_write = pytest.mark.parametrize("path", list(WRITES))


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    srv = start_server(mp, tmp_path_factory.mktemp("energy_app"))
    for name, role in (("ops", "operator"), ("vic", "viewer")):
        srv.app.store.create_user(name, PASSWORD, role)
    yield srv
    srv.shutdown()
    srv.server_close()
    mp.undo()


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    """Point every path the energy module writes to at a temp root; no venue is set, so no forecast is fetched."""
    root = tmp_path / "root"
    root.mkdir()
    cfg = json.loads(energy.CONFIG.read_text())
    cfg["venue"].update(lat=None, lon=None)
    (root / "energy.json").write_text(json.dumps(cfg))
    runs, keys = root / "runs" / "energy", root / "keys"
    for name, value in {"REPO": root, "CONFIG": root / "energy.json", "RUNS": runs, "LEDGER": runs / "ledger.jsonl", "KEYS": keys,
                        "PRIVATE_KEY": keys / "energy_mldsa65.key", "PUBLIC_KEY": keys / "energy_mldsa65.pub.pem",
                        "_ledger": None, "_last_sign": [0.0]}.items():
        monkeypatch.setattr(energy, name, value)
    return root


def client(server, user=None):
    c = Client(server.server_address[1])
    if user:
        assert c.login(user)[0] == 200
    return c


def origin(server):
    return {"Origin": f"http://127.0.0.1:{server.server_address[1]}"}


def written(root):
    return sorted(p.relative_to(root).as_posix() for d in ("runs", "keys") for p in (root / d).rglob("*") if p.is_file())


def refused(root, response, status, code):
    assert (response[0], response[1].get("error", {}).get("code")) == (status, code), response
    assert written(root) == []


# ----- access -----
@each_write
def test_write_signed_out_is_401(server, store, path):
    refused(store, client(server).post(path, WRITES[path], headers=origin(server)), 401, "unauthenticated")


@each_write
def test_write_as_viewer_is_403(server, store, path):
    refused(store, client(server, "vic").post(path, WRITES[path], headers=origin(server)), 403, "forbidden")


@each_write
@pytest.mark.parametrize("token", [None, "0" * 64])
def test_write_needs_the_csrf_token(server, store, path, token):
    h = origin(server) | ({"X-CSRF-Token": token} if token else {})
    refused(store, client(server, "ops").post(path, WRITES[path], headers=h, csrf=False), 403, "csrf")


@each_write
@pytest.mark.parametrize("header", [{"Origin": "http://other.example"}, {}])
def test_write_needs_the_same_origin(server, store, path, header):
    refused(store, client(server, "ops").post(path, WRITES[path], headers=header), 403, "bad_origin")


@each_write
def test_write_after_logout_is_401(server, store, path):
    c = client(server, "ops")
    old = dict(c.cookies)
    assert c.post("/api/auth/logout")[0] == 200
    c.cookies = old  # the same cookie and token again
    refused(store, c.post(path, WRITES[path], headers=origin(server)), 401, "unauthenticated")


@each_write
def test_access_is_checked_before_the_body(server, store, path):
    h = origin(server) | {"Content-Type": "application/json"}
    refused(store, client(server).post(path, b"{not json", headers=h), 401, "unauthenticated")


def test_unknown_energy_write_is_401_signed_out(server, store):
    refused(store, client(server).post("/api/energy/other", {}, headers=origin(server)), 401, "unauthenticated")


@each_write
def test_connection_stays_usable_after_a_refused_write(server, path):
    c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
    c.request("POST", path, json.dumps(WRITES[path]), origin(server) | {"Content-Type": "application/json"})
    r = c.getresponse()
    r.read()
    assert r.status == 401
    c.request("GET", "/api/energy/session")
    assert c.getresponse().status == 200
    c.close()


class OneConnection:
    """A signed-in browser that sends every request over the same keep-alive connection."""

    def __init__(self, server, cookies=None):
        self.c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
        self.c.connect()
        self.sock, self.cookies, self.origin = self.c.sock, cookies or {}, origin(server)

    def send(self, method, path, body=None):
        h = {"Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items())}
        if method != "GET":
            h |= self.origin | {"Content-Type": "application/json", "X-CSRF-Token": self.cookies.get("atlas_csrf", "")}
        self.c.request(method, path, None if body is None else json.dumps(body), h)
        r = self.c.getresponse()
        assert self.c.sock is self.sock, "the connection was reopened"
        return r.status, json.loads(r.read())


@each_write
@pytest.mark.parametrize("end", ["signed out", "expired", "account deleted"])
def test_ended_session_cannot_write_on_an_open_connection(server, store, path, end):
    db = server.app.store
    db.create_user("tmp", PASSWORD, "operator")
    try:
        s = db.login("tmp", PASSWORD)
        c = OneConnection(server, {"atlas_session": s["token"], "atlas_csrf": s["csrf"]})
        assert c.send("GET", "/api/me")[1]["user"]["username"] == "tmp"
        if end == "signed out":
            db.logout(s["token"])
        elif end == "expired":
            with db.db() as conn:
                conn.execute("UPDATE sessions SET expires=1 WHERE username='tmp'")
        else:
            db.delete_user("tmp")
        refused(store, c.send("POST", path, WRITES[path]), 401, "unauthenticated")
        c.c.close()
    finally:
        db.delete_user("tmp")


@each_write
def test_sign_in_counts_on_an_already_open_connection(server, path):
    c = OneConnection(server)
    assert c.send("GET", "/api/me")[1]["user"] is None
    s = server.app.store.login("ops", PASSWORD)
    c.cookies = {"atlas_session": s["token"], "atlas_csrf": s["csrf"]}
    status, body = c.send("POST", path, WRITES[path])
    c.c.close()
    assert status == 201, body


def test_operator_can_record_and_read_back_a_session(server, store):
    c = client(server, "ops")
    status, body = c.post("/api/energy/session", WRITES["/api/energy/session"], headers=origin(server))
    assert (status, body) == (201, {"file": f"runs/energy/session-{SID}.jsonl", "appended": 1})
    status, body = client(server).get("/api/energy/session")
    assert status == 200 and body["session"] == SID and body["readings"] == [READING]


def test_operator_can_sign_a_decision(server, store):
    status, body = client(server, "ops").post("/api/energy/decision", WRITES["/api/energy/decision"], headers=origin(server))
    assert status == 201 and body["entry"]["index"] == 0 and body["entry"]["alg"] == "ML-DSA-65", body
    assert len(energy.LEDGER.read_text().splitlines()) == 1


@pytest.mark.parametrize("path", ["/api/energy/forecast", "/api/energy/session"])
def test_reads_stay_public(server, path):
    assert client(server).get(path)[0] == 200


# ----- storage limits -----
LINE = len(json.dumps(energy.clean_reading(READING), ensure_ascii=False).encode()) + 1


def upload(n=1, sid=SID):
    return energy.save_session({"session": sid, "readings": [READING] * n})


def sizes():
    return {p.name: p.stat().st_size for p in energy.RUNS.glob("session-*")}


def full(code, **kw):
    before = sizes()
    with pytest.raises(energy.EnergyError) as e:
        upload(**kw)
    assert (e.value.status, e.value.code) == (507, code)
    assert sizes() == before


def test_an_eight_hour_session_fits(server):
    for _ in range(8):
        upload(3600)
    assert sizes() == {f"session-{SID}.jsonl": 28800 * LINE}
    assert 28800 * 250 < energy.SESSION_MAX_BYTES < energy.SESSIONS_MAX_BYTES


def test_one_session_file_is_capped(monkeypatch):
    monkeypatch.setattr(energy, "SESSION_MAX_BYTES", 3 * LINE, raising=False)
    upload(2)
    full("session_full", n=2)
    upload(1)  # exactly at the cap
    full("session_full", n=1)
    upload(1, sid="20261121T101501Z")  # other sessions are unaffected


def test_all_session_files_together_are_capped(monkeypatch):
    monkeypatch.setattr(energy, "SESSIONS_MAX_BYTES", 3 * LINE, raising=False)
    upload(2)
    full("storage_full", n=2, sid="20261121T101501Z")
    upload(1, sid="20261121T101501Z")
    full("storage_full", n=1)


def test_number_of_session_files_is_capped(monkeypatch):
    monkeypatch.setattr(energy, "SESSIONS_MAX_FILES", 2, raising=False)
    upload()
    upload(sid="20261121T101501Z")
    full("storage_full", sid="20261121T101502Z")
    upload()  # an open session can continue


def test_a_full_store_answers_507_over_http(server, monkeypatch):
    monkeypatch.setattr(energy, "SESSION_MAX_BYTES", 0, raising=False)
    r = client(server, "ops").post("/api/energy/session", WRITES["/api/energy/session"], headers=origin(server))
    assert (r[0], r[1].get("error", {}).get("code")) == (507, "session_full"), r


def test_concurrent_uploads_cannot_pass_the_caps(monkeypatch):
    monkeypatch.setattr(energy, "SESSION_MAX_BYTES", 5 * LINE, raising=False)
    monkeypatch.setattr(energy, "SESSIONS_MAX_BYTES", 12 * LINE, raising=False)
    gate, results = threading.Barrier(40), []

    def work(i):
        gate.wait()
        try:
            upload(sid=f"20261121T10150{i % 4}Z")
            results.append("ok")
        except energy.EnergyError as e:
            results.append(e.code)

    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        threads = [threading.Thread(target=work, args=(i,)) for i in range(40)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        sys.setswitchinterval(old)
    assert len(results) == 40 and results.count("ok") == 12
    assert sum(sizes().values()) == 12 * LINE and max(sizes().values()) <= 5 * LINE


def test_a_failed_write_leaves_the_recording_unchanged(monkeypatch):
    upload(2)
    before = sizes()

    def half(fh, data):
        fh.write(data[: len(data) // 2])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(energy, "_write_all", half, raising=False)
    for sid in (SID, "20261121T101501Z"):  # an existing file and a new one
        with pytest.raises(energy.EnergyError) as e:
            upload(3, sid=sid)
        assert (e.value.status, e.value.code) == (507, "write_failed")
        assert sizes() == before


def test_latest_session_returns_only_the_last_readings():
    energy.save_session({"session": SID, "readings": [READING | {"ts": i} for i in range(50)]})
    assert [r["ts"] for r in energy.latest_session(limit=3)["readings"]] == [47, 48, 49]
