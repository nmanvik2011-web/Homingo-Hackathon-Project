"""Web UI. Run: python -m sketch_doctor.web  then open http://127.0.0.1:5000"""
import argparse
import difflib
import json
import queue
import re
import tempfile
import threading
from pathlib import Path

from flask import Flask, Response, abort, jsonify, request, send_from_directory

from . import agent
from .review import change_report

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT.parent / "examples"
MAX_SKETCH_CHARS = 50_000
FQBN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*(:[A-Za-z0-9_.\-]+){2}(:[A-Za-z0-9_.=,\-]+)?$")

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 200_000  # bytes; reject oversized requests early
busy = threading.Lock()  # one agent run at a time


@app.errorhandler(413)
def too_large(_):
    return jsonify(error="That request is too large."), 413


def _example_names():
    return sorted(p.name for p in EXAMPLES.iterdir() if p.is_dir()) if EXAMPLES.exists() else []


@app.get("/")
def index():
    return send_from_directory(ROOT / "static", "index.html")


@app.get("/api/examples")
def list_examples():
    return jsonify(_example_names())


@app.get("/api/examples/<name>")
def get_example(name):
    if name not in _example_names():  # only names from the directory listing
        abort(404)
    return jsonify({"code": (EXAMPLES / name / f"{name}.ino").read_text(encoding="utf-8")})


@app.post("/api/fix")
def fix():
    data = request.get_json(silent=True) or {}
    code = str(data.get("sketch", ""))
    fqbn = str(data.get("fqbn", "arduino:avr:uno"))
    hint = str(data.get("hint", ""))[:2000]
    if not code.strip() or len(code) > MAX_SKETCH_CHARS:
        return jsonify(error="Sketch is empty or too large"), 400
    if not FQBN_RE.match(fqbn):
        return jsonify(error="Invalid board (FQBN)"), 400
    if not busy.acquire(blocking=False):
        return jsonify(error="Another run is in progress. Try again in a moment."), 429

    events = queue.Queue()

    def work():
        try:
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp) / "sketch"  # folder name must match the .ino name
                folder.mkdir()
                ino = folder / "sketch.ino"
                ino.write_text(code, encoding="utf-8")
                res = agent.run_agent(folder, fqbn, hint,
                                      allow_install=bool(data.get("allow_install")),
                                      log=lambda *_: None, on_event=events.put)
                fixed_code = ino.read_text(encoding="utf-8")
                diff = "".join(difflib.unified_diff(
                    code.splitlines(True), fixed_code.splitlines(True), "original", "fixed"))
                events.put({"type": "done", **res, "diff": diff, "code": fixed_code,
                            "review": change_report(code, fixed_code)})
        except Exception as e:
            events.put({"type": "error", "message": str(e)})
        finally:
            busy.release()  # release first so a new request right after the stream ends is accepted
            events.put(None)

    threading.Thread(target=work, daemon=True).start()

    def stream():
        while (ev := events.get()) is not None:
            yield json.dumps(ev) + "\n"

    return Response(stream(), mimetype="application/x-ndjson",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})  # no proxy buffering


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sketch Doctor web UI (localhost only).")
    ap.add_argument("--port", type=int, default=5000)
    args = ap.parse_args(argv)
    app.run(host="127.0.0.1", port=args.port)  # localhost only on purpose


if __name__ == "__main__":
    main()
