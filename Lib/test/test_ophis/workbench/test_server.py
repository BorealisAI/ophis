"""The MCP server: token required, tools delegate to the current session, a
client connection flips `connected`, discovery file written and removed."""
import asyncio
import json
import os
import stat
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

mcp = pytest.importorskip("mcp")
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from ophis.resolve import FailureContext
from ophis.workbench import server as W, session as S


@pytest.fixture
def srv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    S.close_current()
    s = W.serve(port=0, breakpoint_hook=False, failures=False)
    yield s
    W.stop()
    S.close_current()


def _call(srv, name, args=None, token=None):
    headers = {"Authorization": f"Bearer {token if token is not None else srv.token}"}

    async def go():
        async with streamable_http_client(srv.url, http_client=create_mcp_http_client(headers=headers)) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                res = await s.call_tool(name, args or {})
                return json.loads(res.content[0].text)
    return asyncio.run(go())


def _list(srv):
    async def go():
        headers = {"Authorization": f"Bearer {srv.token}"}
        async with streamable_http_client(srv.url, http_client=create_mcp_http_client(headers=headers)) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return sorted(t.name for t in (await s.list_tools()).tools)
    return asyncio.run(go())


def test_lists_the_ten_tools(srv):
    assert _list(srv) == sorted(["status", "frames", "locals", "source", "evaluate",
                                 "swap", "revert", "rerun", "persist", "finish"])


def test_rejects_a_wrong_token(srv):
    with pytest.raises(Exception):
        _call(srv, "status", token="nope")
    assert srv.connected is False
    # The MCP client wraps the transport failure in an ExceptionGroup whose
    # leaves are a generic MCPError with no HTTP status attached (verified:
    # it never carries an httpx status error), so check the actual boundary
    # directly -- the Bearer middleware itself must answer 401.
    req = urllib.request.Request(srv.url, data=b"{}", headers={"Authorization": "Bearer nope"}, method="POST")
    try:
        urllib.request.urlopen(req, timeout=5)
        assert False, "expected HTTPError"
    except urllib.error.HTTPError as e:
        assert e.code == 401


def test_status_with_nothing_parked_says_so_and_marks_connected(srv):
    out = _call(srv, "status")
    assert out.get("parked") is False
    assert srv.connected is True


def test_tools_operate_on_the_parked_session(srv):
    box, ready = {}, threading.Event()

    def work():
        n = 7
        sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
        ready.set()
        box["outcome"] = sess.wait()

    t = threading.Thread(target=work, daemon=True); t.start(); assert ready.wait(5)
    assert _call(srv, "status")["kind"] == "breakpoint"
    assert _call(srv, "locals", {"frame_index": 0})["n"] == "7"
    assert _call(srv, "evaluate", {"frame_index": 0, "expr": "n + 1"}) == {"ok": True, "value": "8"}
    assert _call(srv, "finish", {"action": "continue"})["ok"] is True
    t.join(5)
    assert box["outcome"] == ("continue",)


def test_discovery_file_written_and_removed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = W.serve(port=0, breakpoint_hook=False, failures=False)
    info = W.read_discovery()
    assert info["url"] == s.url and info["token"] == s.token and info["pid"]
    assert "claude mcp add --transport http ophis-workbench" in W.connect_command(info)
    assert s.token in W.connect_command(info)
    mode = stat.S_IMODE(W.discovery_path().stat().st_mode)
    assert mode == 0o600
    W.stop()
    assert W.read_discovery() is None


def test_write_discovery_tightens_a_pre_existing_looser_mode_file(tmp_path, monkeypatch):
    # os.open(..., O_CREAT, 0o600) only sets the mode when it CREATES the
    # file -- an existing file (e.g. left over with a looser umask-default
    # mode) keeps its old mode unless _write_discovery fchmod()s it.
    monkeypatch.chdir(tmp_path)
    S.close_current()
    discovery = W.discovery_path()
    discovery.parent.mkdir(parents=True, exist_ok=True)
    discovery.write_text("{}")
    discovery.chmod(0o644)
    assert stat.S_IMODE(discovery.stat().st_mode) == 0o644

    W.serve(port=0, breakpoint_hook=False, failures=False)
    try:
        assert stat.S_IMODE(discovery.stat().st_mode) == 0o600
    finally:
        W.stop()
        S.close_current()


def test_serve_is_idempotent(srv):
    assert W.serve(port=0) is srv


def test_stop_removes_the_file_it_wrote_even_after_a_chdir(tmp_path, monkeypatch):
    # discovery_path() is cwd-relative; stop() must unlink the path it wrote
    # at start(), not whatever discovery_path() resolves to NOW -- otherwise
    # a chdir between serve() and stop() (ordinary for `run script.py`, which
    # serves before running the target) leaves this server's own token file
    # behind and can delete an unrelated directory's discovery file instead.
    started_dir, other_dir = tmp_path / "started", tmp_path / "other"
    started_dir.mkdir(); other_dir.mkdir()
    monkeypatch.chdir(started_dir)
    S.close_current()
    W.serve(port=0, breakpoint_hook=False, failures=False)
    written = started_dir / ".ophis" / "workbench.json"
    assert written.exists()

    monkeypatch.chdir(other_dir)
    W.stop()

    assert not written.exists(), "stop() must remove the file it actually wrote"
    assert not (other_dir / ".ophis").exists(), "stop() must not touch the new cwd's .ophis at all"
    S.close_current()


def test_serve_idempotent_warns_when_flags_disagree(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    S.close_current()
    s = W.serve(port=0, breakpoint_hook=False, failures=False)
    capsys.readouterr()  # discard the "serving on ..." startup line

    s2 = W.serve(port=0, breakpoint_hook=True, failures=True)

    assert s2 is s, "idempotence wins: the running server is returned regardless"
    err = capsys.readouterr().err
    assert "already serving; ignoring" in err
    assert "breakpoint_hook=True" in err
    assert "failures=True" in err
    W.stop()
    S.close_current()


def test_main_thread_only_declines_off_the_main_thread_but_calls_on_it():
    """start() wraps prev_handler (the live-healing model handler, say) with
    this helper before chaining it after the workbench handler -- otherwise a
    workbench decline off the main thread (h11's control-flow IndexError on
    uvicorn's event-loop thread, for instance) would fall through to
    prev_handler on that same thread and let it resolve HTTP parsing."""
    calls = []

    def prev(ctx):
        calls.append(ctx)
        return None

    wrapped = W._main_thread_only(prev)
    box = {}

    def off_main():
        ctx = FailureContext(op="subscript", frame=sys._getframe(0), operands=({}, "k"), exception=KeyError("k"))
        box["out"] = wrapped(ctx)

    t = threading.Thread(target=off_main, daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive()
    assert box["out"] is None
    assert calls == [], "prev_handler must not be called off the main thread"

    main_ctx = FailureContext(op="subscript", frame=sys._getframe(0), operands=({}, "k"), exception=KeyError("k"))
    wrapped(main_ctx)
    assert calls == [main_ctx], "prev_handler must still be called on the main thread"


def _health_url(srv):
    return srv.url.removesuffix("/mcp") + "/health"


def _health(srv, token=None):
    headers = {"Authorization": f"Bearer {token if token is not None else srv.token}"}
    req = urllib.request.Request(_health_url(srv), headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def test_health_requires_a_token(srv):
    req = urllib.request.Request(_health_url(srv), headers={"Authorization": "Bearer nope"}, method="GET")
    try:
        urllib.request.urlopen(req, timeout=5)
        assert False, "expected HTTPError"
    except urllib.error.HTTPError as e:
        assert e.code == 401


def test_health_reports_whether_something_is_parked(srv):
    out = _health(srv)
    assert out == {"parked": False, "kind": None, "qualname": None, "pid": os.getpid()}

    ready = threading.Event()

    def work():
        n = 7
        sess = S.open_session("breakpoint", S.frames_from(S.current_frame()))
        ready.set()
        sess.wait()

    t = threading.Thread(target=work, daemon=True); t.start(); assert ready.wait(5)
    try:
        out = _health(srv)
        assert out["parked"] is True
        assert out["kind"] == "breakpoint"
        assert out["qualname"].endswith("work")
        assert out["pid"] == os.getpid()
    finally:
        S.close_current()
        t.join(5)
