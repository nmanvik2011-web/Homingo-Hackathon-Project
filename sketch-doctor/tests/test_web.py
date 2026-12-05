import json

import pytest

from sketch_doctor import web


@pytest.fixture
def client():
    return web.app.test_client()


def events_of(response):
    return [json.loads(line) for line in response.data.decode().splitlines()]


def test_examples_listing_and_loading(client):
    assert "broken_blink" in client.get("/api/examples").json
    assert "code" in client.get("/api/examples/broken_blink").json
    assert client.get("/api/examples/nope").status_code == 404


def test_rejects_bad_input(client):
    assert client.post("/api/fix", json={"sketch": "  "}).status_code == 400
    assert client.post("/api/fix", json={"sketch": "x", "fqbn": "--help"}).status_code == 400
    assert client.post("/api/fix", json={"sketch": "x" * 60_000}).status_code == 400


def test_streams_events_then_done(client, monkeypatch):
    def stub(folder, fqbn, hint, allow_install=False, log=None, on_event=None):
        on_event({"type": "tool", "step": 1, "name": "compile_sketch", "ok": False, "detail": "error"})
        (folder / "sketch.ino").write_text("void setup() {}\nvoid loop() {}\n")
        return {"fixed": True, "steps": 2, "summary": "ok", "installed": []}

    monkeypatch.setattr(web.agent, "run_agent", stub)
    events = events_of(client.post("/api/fix", json={"sketch": "void setup() {"}))
    assert [e["type"] for e in events] == ["tool", "done"]
    assert events[-1]["fixed"] and events[-1]["diff"] and "review" in events[-1]


def test_second_job_is_refused_while_busy(client):
    assert web.busy.acquire(blocking=False)
    try:
        assert client.post("/api/fix", json={"sketch": "x"}).status_code == 429
    finally:
        web.busy.release()


def test_agent_errors_are_streamed_and_lock_released(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no key")

    monkeypatch.setattr(web.agent, "run_agent", boom)
    events = events_of(client.post("/api/fix", json={"sketch": "x"}))
    assert events[-1]["type"] == "error" and "no key" in events[-1]["message"]
    assert web.busy.acquire(blocking=False)
    web.busy.release()


def test_oversized_request_gets_a_json_413(client):
    r = client.post("/api/fix", data="x" * 300_000, content_type="application/json")
    assert r.status_code == 413 and "too large" in r.get_json()["error"]


def test_stream_headers_disable_proxy_buffering(client, monkeypatch):
    monkeypatch.setattr(web.agent, "run_agent", lambda folder, *a, **k: {
        "fixed": True, "steps": 0, "summary": "", "installed": []})
    r = client.post("/api/fix", json={"sketch": "void setup() {}"})
    assert r.headers["X-Accel-Buffering"] == "no" and "no-cache" in r.headers["Cache-Control"]
