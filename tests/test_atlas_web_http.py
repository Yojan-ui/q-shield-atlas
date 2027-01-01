"""HTTP rules that hold on every route: the login is looked up per request (and during event streams), a request's
body is never read as another request, and unclear body framing is refused at once."""

import http.client
import io
import json
import re
import socket
import threading
import time
import zipfile

import pytest

from atlas_web import server as web
from atlas_web.runner import Run

from .atlas_web_helpers import PASSWORD, Client, start_server


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    srv = start_server(mp, tmp_path_factory.mktemp("http"))
    for name, role in (("ada", "admin"), ("ops", "operator"), ("vic", "viewer")):
        srv.app.store.create_user(name, PASSWORD, role)
    c = Client(srv.server_address[1])
    c.login("ops")
    assert c.post("/api/workspaces", {"id": "bank", "template": "mock_bank"})[0] == 201
    yield srv
    srv.shutdown()
    srv.server_close()
    mp.undo()


@pytest.fixture
def tmp_login(server):
    """An admin session that a test may end."""
    db = server.app.store
    db.create_user("tmp", PASSWORD, "admin")
    yield db.login("tmp", PASSWORD)
    db.delete_user("tmp")


def login_headers(server, s=None):
    h = {"Origin": f"http://127.0.0.1:{server.server_address[1]}", "Content-Type": "application/json"}
    if s:
        h |= {"Cookie": f"atlas_session={s['token']}; atlas_csrf={s['csrf']}", "X-CSRF-Token": s["csrf"]}
    return h


def as_user(server, name):
    return login_headers(server, server.app.store.login(name, PASSWORD) if name else None)


class Raw:
    """A plain socket: exact control over what is sent, and when."""

    def __init__(self, server):
        self.host = f"127.0.0.1:{server.server_address[1]}"
        self.s = socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=10)

    def head(self, method, path, headers=(), version="1.1"):
        lines = headers.items() if isinstance(headers, dict) else headers
        self.s.sendall(f"{method} {path} HTTP/{version}\r\nHost: {self.host}\r\n".encode()
                       + "".join(f"{k}: {v}\r\n" for k, v in lines).encode() + b"\r\n")

    def until(self, done=lambda out: False, timeout=10.0):
        """Everything received until `done(out)`, the server closes, or the time is up; and whether it closed."""
        out, end = b"", time.monotonic() + timeout
        while not done(out) and (left := end - time.monotonic()) > 0:
            self.s.settimeout(left)
            try:
                data = self.s.recv(1 << 16)
            except TimeoutError:
                break
            except ConnectionResetError:
                return out, True
            if not data:
                return out, True
            out += data
        return out, False


def statuses(out):
    return [int(x) for x in re.findall(rb"HTTP/1\.1 (\d{3})", out)]


# ----- a. the login is looked up for every request -----
class OneConnection:
    def __init__(self, server, headers):
        self.c, self.headers = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30), headers
        self.c.connect()
        self.sock = self.c.sock

    def send(self, method, path, body=None):
        self.c.request(method, path, None if body is None else json.dumps(body), self.headers)
        r = self.c.getresponse()
        assert self.c.sock is self.sock, "the connection was reopened"
        return r.status, json.loads(r.read())


def end_login(server, s, how):
    db = server.app.store
    if how == "signed out":
        db.logout(s["token"])
    elif how == "expired":
        with db.db() as c:
            c.execute("UPDATE sessions SET expires=1 WHERE username='tmp'")
    else:
        db.delete_user("tmp")


each_end = pytest.mark.parametrize("how", ["signed out", "expired", "account deleted"])


@each_end
@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/workspaces", None), ("POST", "/api/workspaces", {"id": "late", "template": "mock_bank"}), ("GET", "/api/users", None),
    ("POST", "/api/users", {"username": "late", "password": PASSWORD, "role": "admin"}), ("GET", "/api/workspaces/bank/results", None),
    ("PUT", "/api/workspaces/bank/estimate", {"threshold_weeks": 3}), ("POST", "/api/quantum/run", {"ws": "bank"})])
def test_ended_login_stops_on_an_open_connection(server, tmp_login, how, method, path, body):
    c = OneConnection(server, login_headers(server, tmp_login))
    assert c.send("GET", "/api/me")[1]["user"]["username"] == "tmp"
    end_login(server, tmp_login, how)
    status, reply = c.send(method, path, body)
    assert (status, reply.get("error", {}).get("code")) == (401, "unauthenticated"), reply
    assert c.send("GET", "/api/me")[1]["user"] is None
    c.c.close()


def test_sign_in_counts_on_an_already_open_connection(server):
    c = OneConnection(server, {})
    assert c.send("GET", "/api/me")[1]["user"] is None
    c.headers = as_user(server, "ops")
    assert c.send("GET", "/api/me")[1]["user"]["username"] == "ops"
    c.c.close()


class BusyRun:
    ws_id, events = "bank", []

    def __init__(self, busy):
        self.busy = busy

    def wait(self, after, timeout):
        time.sleep(0.02 if self.busy else min(timeout, 0.5))
        return [{"type": "log", "seq": after, "line": "x"}] if self.busy else []


STREAMS = ["/api/events?ws=demo", "/api/events?ws=bank", "idle run", "busy run"]


def open_stream(server, monkeypatch, which, headers):
    monkeypatch.setattr(web, "SSE_RECHECK_S", 0.2, raising=False)
    path = which
    if which.endswith("run"):
        monkeypatch.setattr(server.app.runs, "get", lambda _id: BusyRun(which == "busy run"))
        path = "/api/workspaces/bank/runs/0123456789abcdef/events"
    c = Raw(server)
    c.head("GET", path, headers)
    out, closed = c.until(lambda o: b"\r\n\r\n" in o)
    assert statuses(out) == [200] and not closed
    return c


@each_end
@pytest.mark.parametrize("which", STREAMS)
def test_event_stream_ends_with_the_login(server, monkeypatch, tmp_login, which, how):
    c = open_stream(server, monkeypatch, which, login_headers(server, tmp_login))
    end_login(server, tmp_login, how)
    assert c.until()[1], "the stream is still open"


@pytest.mark.parametrize("which", STREAMS)
def test_event_stream_stays_open_while_signed_in(server, monkeypatch, which):
    c = open_stream(server, monkeypatch, which, as_user(server, "vic"))
    assert not c.until(timeout=1.2)[1]
    c.s.close()


@pytest.mark.parametrize("last_id", [2, 9])
def test_finished_run_stream_ends_when_everything_was_received(server, monkeypatch, last_id):
    run = Run("0123456789abcdef", "bank", "ops", "pipeline", {})
    run.emit("line", text="a")
    run.emit("line", text="b")
    run.emit("run_end", status="PASS")
    run.status = "PASS"
    monkeypatch.setattr(server.app.runs, "get", lambda _id: run)
    c = Raw(server)
    c.head("GET", f"/api/workspaces/bank/runs/{run.id}/events", as_user(server, "vic") | {"Last-Event-ID": last_id})
    out, closed = c.until()
    assert statuses(out) == [200] and closed and b"event:" not in out


def test_run_end_is_delivered_when_the_status_changes_first(server, monkeypatch):
    run = Run("0123456789abcdee", "bank", "ops", "pipeline", {})
    run.emit("line", text="a")
    monkeypatch.setattr(server.app.runs, "get", lambda _id: run)
    c = Raw(server)
    c.head("GET", f"/api/workspaces/bank/runs/{run.id}/events", as_user(server, "vic"))
    assert b'"text": "a"' in c.until(lambda o: b'"text": "a"' in o)[0]
    run.status = "PASS"  # the runner sets the status, then emits run_end
    with run.cond:
        run.cond.notify_all()
    time.sleep(0.3)
    run.emit("run_end", status="PASS")
    out, closed = c.until()
    assert b"event: run_end" in out and closed


def make_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("app/main.py", "print('hello')\n" * 50)
    return buf.getvalue()


@pytest.mark.parametrize("path,ctype,body", [("/api/workspaces", "application/json", b'{"id": "midway", "template": "mock_bank"}'),
                                             ("/api/workspaces/bank/upload", "application/zip", make_zip())])
def test_login_that_ends_during_the_body_changes_nothing(server, tmp_login, path, ctype, body):
    src = server.app.store
    c = Raw(server)
    c.head("POST", path, login_headers(server, tmp_login) | {"Content-Type": ctype, "Content-Length": len(body)})
    c.s.sendall(body[:10])
    time.sleep(0.3)
    src.logout(tmp_login["token"])
    c.s.sendall(body[10:])
    assert statuses(c.until(lambda o: b'"}}' in o)[0]) == [401]
    ops = OneConnection(server, as_user(server, "ops"))
    assert ops.send("GET", "/api/workspaces/midway")[0] == 404
    assert (ops.send("GET", "/api/workspaces/bank")[1].get("source") or {}).get("kind") != "zip"
    ops.c.close()


@pytest.mark.parametrize("path,body", [("/api/workspaces", {"id": "short", "template": "mock_bank"}),
                                       ("/api/users", {"username": "short", "password": PASSWORD, "role": "admin"})])
@pytest.mark.parametrize("ended", [True, False])
def test_a_body_shorter_than_declared_changes_nothing(server, tmp_login, path, body, ended):
    c = Raw(server)
    c.head("POST", path, login_headers(server, tmp_login) | {"Content-Length": 1000})
    c.s.sendall(json.dumps(body).encode())  # complete JSON, but not the declared length
    time.sleep(0.3)
    if ended:
        server.app.store.logout(tmp_login["token"])
    c.s.shutdown(socket.SHUT_WR)
    out, closed = c.until()
    assert statuses(out) == [400] and b'"short_body"' in out and closed
    assert "short" not in [u["username"] for u in server.app.store.list_users()]
    ops = OneConnection(server, as_user(server, "ops"))
    assert ops.send("GET", "/api/workspaces/short")[0] == 404
    ops.c.close()


# ----- b. a body is never read as a request -----
def inner(server):
    return f"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{server.server_address[1]}\r\n\r\n".encode()


OTHER = {"Origin": "http://other.example"}
UNREAD = [  # (label, method, path, user, header changes, expected status)
    ("cross-origin", "POST", "/api/workspaces", "ops", OTHER, 403), ("cross-origin energy", "POST", "/api/energy/session", "ops", OTHER, 403),
    ("missing Origin", "POST", "/api/energy/session", "ops", {"Origin": None}, 403),
    ("signed out", "POST", "/api/workspaces", None, {}, 401), ("signed out energy", "POST", "/api/energy/session", None, {}, 401),
    ("wrong role", "POST", "/api/users", "vic", {}, 403), ("csrf", "POST", "/api/workspaces", "ops", {"X-CSRF-Token": "no"}, 403),
    ("404 api", "POST", "/api/nope", "ops", {}, 404), ("404 energy", "POST", "/api/energy/other", "ops", {}, 404),
    ("405 api", "PUT", "/api/workspaces", "ops", {}, 405), ("405 page", "POST", "/", "ops", {}, 405), ("DELETE", "DELETE", "/api/users/none", "ada", {}, 404),
    ("415 login", "POST", "/api/auth/login", None, {"Content-Type": "text/plain"}, 415),
    ("415 json", "POST", "/api/workspaces", "ops", {"Content-Type": "text/plain"}, 415), ("415 upload", "POST", "/api/workspaces/bank/upload", "ops", {}, 415),
    ("GET api", "GET", "/api/stages", None, {}, 200), ("GET page", "GET", "/", None, {}, 200), ("GET missing file", "GET", "/keys/x", None, {}, 404),
    ("HEAD", "HEAD", "/", None, {}, 200), ("body not needed", "POST", "/api/auth/logout", "ops", {}, 200),
]


@pytest.mark.parametrize("method,path,user,change,status", [x[1:] for x in UNREAD], ids=[x[0] for x in UNREAD])
def test_unread_body_is_not_a_request(server, method, path, user, change, status):
    body = inner(server)
    h = {k: v for k, v in (as_user(server, user) | change | {"Content-Length": len(body)}).items() if v is not None}
    c = Raw(server)
    c.head(method, path, h)
    c.s.sendall(body)
    c.head("GET", "/api/me", {"Connection": "close"})  # a real next request still works: the connection is kept
    out, closed = c.until()
    assert statuses(out) == [status, 200] and closed
    assert b'"service": "atlas_web"' not in out and b'"kiosk"' in out


def test_unread_body_after_a_handler_error(server, monkeypatch):
    def fail():
        raise RuntimeError("test")

    monkeypatch.setattr(server.app.store, "list_users", fail)
    body, c = inner(server), Raw(server)
    c.head("GET", "/api/users", as_user(server, "ada") | {"Content-Length": len(body)})
    c.s.sendall(body)
    c.head("GET", "/api/me", {"Connection": "close"})
    out, _ = c.until()
    assert statuses(out) == [500, 200] and b'"service": "atlas_web"' not in out


@pytest.mark.parametrize("method,length,status", [("POST", web.JSON_MAX + 1, 413), ("PATCH", None, 501)])
def test_connection_closes_when_the_body_is_not_drained(server, method, length, status):
    body, c = inner(server), Raw(server)
    c.head(method, "/api/auth/login", login_headers(server) | {"Content-Length": length or len(body)})
    c.s.sendall(body)
    out, closed = c.until()
    assert statuses(out) == [status] and closed and b"connection: close" in out.lower()


@pytest.mark.parametrize("path,ctype,status", [("/api/auth/login", "application/json", 413), ("/api/workspaces/bank/upload", "text/plain", 415),
                                               ("/api/workspaces/bank/upload", "application/zip", 413)])
def test_a_client_that_sends_everything_first_can_read_the_refusal(server, monkeypatch, path, ctype, status):
    lim = web.limits() | {"upload_max_bytes": 1 << 20}
    monkeypatch.setattr(web, "limits", lambda: lim)
    for _ in range(3):
        c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
        c.request("POST", path, bytes(30 << 20), as_user(server, "ops") | {"Content-Type": ctype})
        r = c.getresponse()
        assert r.status == status and json.loads(r.read())["error"]["code"]
        c.close()


def test_a_refusal_does_not_wait_for_the_body(server, monkeypatch):
    monkeypatch.setattr(web, "DRAIN_S", 60, raising=False)
    c = Raw(server)
    c.head("POST", "/api/workspaces", login_headers(server) | {"Content-Length": 1000})
    assert statuses(c.until(lambda o: b'"}}' in o)[0]) == [401]
    c.s.close()


def test_the_wait_for_a_refused_body_is_bounded(server, monkeypatch):
    monkeypatch.setattr(web, "DRAIN_S", 0.3, raising=False)
    c = Raw(server)
    c.head("POST", "/api/workspaces", login_headers(server) | {"Content-Length": 1000})
    out, closed = c.until()
    assert statuses(out) == [401] and closed, "still waiting for a body that never comes"


def test_a_refused_body_that_keeps_trickling_is_given_up(server, monkeypatch):
    monkeypatch.setattr(web, "DRAIN_S", 0.2, raising=False)

    class Trickle:
        def settimeout(self, _seconds):
            pass

        def read1(self, _n):
            time.sleep(0.02)
            return b"x"

    h = object.__new__(web.make_handler(server.app))
    h.connection = h.rfile = Trickle()
    h.close_connection, h._left = False, 100  # 2 s of trickle
    h._drain()
    assert h._left > 0 and h.close_connection


def test_a_slow_body_is_accepted_also_after_a_refusal(server, monkeypatch):
    monkeypatch.setattr(web, "DRAIN_S", 1, raising=False)
    c, data = Raw(server), make_zip()
    c.head("POST", "/api/nope", login_headers(server) | {"Content-Length": 2})
    c.s.sendall(b"{}")
    assert statuses(c.until(lambda o: b'"}}' in o)[0]) == [401]
    c.head("POST", "/api/workspaces/bank/upload", as_user(server, "ops") | {"Content-Type": "application/zip", "Content-Length": len(data)})
    for i in range(0, len(data), len(data) // 2):
        time.sleep(1.3)  # longer than DRAIN_S: that limit is only for bodies no route reads
        c.s.sendall(data[i:i + len(data) // 2])
    assert statuses(c.until(lambda o: b'"sha256"' in o)[0]) == [200]


# ----- c. unclear framing is refused at once -----
BAD = [("negative", [("Content-Length", "-1")], 400), ("plus", [("Content-Length", "+5")], 400), ("underscore", [("Content-Length", "1_0")], 400),
       ("inner space", [("Content-Length", "1 0")], 400), ("folded", [("Content-Length", "1\r\n 0")], 400), ("empty", [("Content-Length", "")], 400),
       ("hex", [("Content-Length", "0x5")], 400), ("Unicode digits", [("Content-Length", "\u0665")], 400), ("superscript", [("Content-Length", "\u00b2")], 400),
       ("5000 digits", [("Content-Length", "9" * 5000)], 400), ("20 digits", [("Content-Length", "9" * 20)], 400),
       ("same twice", [("Content-Length", "2"), ("content-length", "2")], 400), ("conflicting", [("Content-Length", "2"), ("Content-Length", "40")], 400),
       ("bare CR hides length", [("X", "a\r\rContent-Length: 5")], 400), ("bare CR hides chunked", [("X", "a\r\rTransfer-Encoding: chunked")], 400),
       ("bare CR after length", [("Content-Length", "2"), ("X", "a\r\rTransfer-Encoding: chunked")], 400),
       *[(f"{ctype.split(';')[0]} hides {name}", [("Content-Type", ctype), ("X", f"a\r\r--b--\r{line}")], 400)
         for ctype in ("multipart/form-data; boundary=b", "multipart/digest; boundary=b", "message/rfc822", "message/delivery-status")
         for name, line in (("length", "Content-Length: 5"), ("chunked", "Transfer-Encoding: chunked"))],
       ("list", [("Content-Length", "2, 2")], 400), ("space before colon", [("Content-Length ", "2")], 400),
       ("chunked", [("Transfer-Encoding", "chunked")], 501), ("identity", [("Transfer-Encoding", "identity")], 501),
       ("chunked and length", [("Content-Length", "2"), ("Transfer-Encoding", "chunked")], 501)]


@pytest.mark.parametrize("headers,status", [x[1:] for x in BAD], ids=[x[0] for x in BAD])
@pytest.mark.parametrize("method,path,ctype", [("POST", "/api/auth/login", "application/json"), ("GET", "/", "text/plain"),
                                               ("POST", "/api/workspaces/bank/upload", "application/zip")], ids=["login", "page", "upload"])
def test_unclear_framing_is_refused_at_once(server, method, path, ctype, headers, status):
    c = Raw(server)
    c.head(method, path, headers if headers[0][0] == "Content-Type" else [("Content-Type", ctype), *headers])
    c.s.sendall(inner(server))
    out, closed = c.until()
    assert statuses(out) == [status] and closed
    assert b"connection: close" in out.lower() and b'"code": "bad_framing"' in out


@pytest.mark.parametrize("ctype", [None, "application/json", "text/plain", "application/zip", "application/x-www-form-urlencoded",
                                   "multipart/form-data; boundary=x", "multipart/form-data", "multipart/digest; boundary=x",
                                   "message/rfc822", "message/delivery-status", "message/partial"])
def test_ordinary_headers_are_not_called_unclear(server, ctype):
    c = Raw(server)
    c.head("GET", "/api/stages", {"Accept": "*/*", "Content-Length": 2, "X-Empty": ""} | ({"Content-Type": ctype} if ctype else {}))
    c.s.sendall(b"{}")
    assert statuses(c.until(lambda o: b'"stages"' in o)[0]) == [200]
    c.s.close()


def test_expect_continue(server):
    c = Raw(server)
    body = json.dumps({"username": "ops", "password": PASSWORD}).encode()
    c.head("POST", "/api/auth/login", login_headers(server) | {"Expect": "100-continue", "Content-Length": len(body)})
    assert statuses(c.until(lambda o: b"\r\n\r\n" in o)[0]) == [100]
    c.s.sendall(body)
    assert statuses(c.until(lambda o: b'"username"' in o)[0]) == [200]
    c.head("POST", "/api/auth/login", login_headers(server) | {"Expect": "100-continue", "Content-Length": "-1"})
    assert statuses(c.until()[0]) == [400]  # no "100 Continue" for a body that will be refused


def test_http_1_0_client_and_padded_length(server):
    c = Raw(server)
    body = json.dumps({"username": "ops", "password": PASSWORD}).encode()
    c.head("POST", "/api/auth/login", login_headers(server) | {"Content-Length": f" {len(body)} \t"}, version="1.0")
    c.s.sendall(body)
    out, closed = c.until()
    assert statuses(out) == [200] and closed and b'"ops"' in out


def test_keep_alive_serves_many_requests_on_one_connection(server):
    c = OneConnection(server, as_user(server, "ops"))
    for _ in range(5):
        assert c.send("GET", "/api/me")[0] == 200
        assert c.send("PUT", "/api/workspaces/bank/estimate", {"threshold_weeks": 3})[0] == 200
        assert c.send("POST", "/api/nope", {"a": "b" * 200_000})[0] == 404
    c.c.close()


def test_refused_requests_waiting_for_their_body_do_not_block_others(server, monkeypatch):
    monkeypatch.setattr(web, "DRAIN_S", 60, raising=False)
    socks = []
    for _ in range(10):  # each one is answered, then its thread waits for the rest of the body
        c = Raw(server)
        c.head("POST", "/api/workspaces", login_headers(server) | {"Content-Length": 500})
        assert statuses(c.until(lambda o: b'"}}' in o)[0]) == [401]
        socks.append(c)
    before = threading.active_count()
    assert Client(server.server_address[1]).get("/api/health")[0] == 200
    for c in socks:
        c.s.close()
    end = time.monotonic() + 20
    while threading.active_count() > before - 10 and time.monotonic() < end:
        time.sleep(0.05)
    assert threading.active_count() <= before - 10  # their threads end with the connections
