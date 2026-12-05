"""Tools the agent can call. File access is locked to the work folder, and
library installs are opt-in, limited, and restricted to search results."""
import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import simulate
from .lint import lint

MAX_OUTPUT = 4000          # characters of CLI output sent back to the model
MAX_READ_CHARS = 50_000     # longest file the agent can read in one go
MAX_SEARCH_RESULTS = 10
MAX_INSTALLS = 3           # per run
# Library names/queries: no leading dash, so they can never be read as CLI flags.
LIB_TEXT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,79}$")


@dataclass
class ToolContext:
    workdir: Path
    fqbn: str
    allow_install: bool = False
    installs_left: int = MAX_INSTALLS
    seen_libs: set = field(default_factory=set)   # names returned by search this run
    installed: list = field(default_factory=list)
    can_simulate: bool = field(init=False, default=False)

    def __post_init__(self):
        self.can_simulate = simulate.available(self.fqbn)


def _safe_path(workdir: Path, rel: str) -> Path:
    p = (workdir / rel).resolve()
    if not p.is_relative_to(workdir.resolve()):
        raise ValueError("Path escapes the sketch folder")
    return p


def _run_cli(args: list, timeout: int = 120):
    """Run arduino-cli without a shell. Returns (CompletedProcess or None, error)."""
    if shutil.which("arduino-cli") is None:
        return None, "arduino-cli not found on PATH"
    try:
        r = subprocess.run(["arduino-cli", *args], capture_output=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"Timed out after {timeout}s"
    return r, ""


def compile_sketch(ctx: ToolContext) -> dict:
    r, err = _run_cli(["compile", "--fqbn", ctx.fqbn, str(ctx.workdir)])
    if r is None:
        return {"ok": False, "output": err}
    out = (r.stdout + r.stderr).strip()
    return {"ok": r.returncode == 0, "output": out[:MAX_OUTPUT]}


def read_file(ctx: ToolContext, path: str) -> dict:
    try:
        text = _safe_path(ctx.workdir, path).read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return {"ok": False, "error": str(e)}
    if len(text) > MAX_READ_CHARS:
        return {"ok": True, "content": text[:MAX_READ_CHARS], "truncated": True,
                "note": f"File has {len(text)} characters; only the first {MAX_READ_CHARS} are shown."}
    return {"ok": True, "content": text}


def write_file(ctx: ToolContext, path: str, content: str) -> dict:
    try:
        p = _safe_path(ctx.workdir, path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def lint_sketch(ctx: ToolContext) -> dict:
    files = sorted(ctx.workdir.glob("*.ino"))
    if not files:
        return {"ok": False, "error": "No .ino file found"}
    src = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in files)
    extra = "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in sorted(ctx.workdir.rglob("*"))
        if p.is_file() and p.suffix in {".h", ".hpp", ".c", ".cc", ".cpp"}
    )
    findings = lint(src, ctx.fqbn, extra)
    out = {"ok": not findings, "findings": findings}
    if len(files) > 1:
        out["note"] = "Line numbers count all .ino files joined in alphabetical order."
    return out


def simulate_sketch(ctx: ToolContext, seconds=3, inputs=None, analog=None) -> dict:
    if not ctx.can_simulate:
        return {"ok": False, "error": "The simulator is not available here (it needs Node.js with the avr8js "
                                      "package, and an Uno or Nano board)."}
    with tempfile.TemporaryDirectory() as out:
        r, err = _run_cli(["compile", "--fqbn", ctx.fqbn, "--output-dir", out, str(ctx.workdir)])
        if r is None:
            return {"ok": False, "error": err}
        if r.returncode != 0:
            return {"ok": False, "error": "The sketch does not compile, so it cannot be simulated.",
                    "output": (r.stdout + r.stderr).strip()[:MAX_OUTPUT]}
        hexes = [p for p in Path(out).glob("*.hex") if "with_bootloader" not in p.name]
        if not hexes:
            return {"ok": False, "error": "The build produced no .hex file."}
        return simulate.run_hex(hexes[0], {"seconds": seconds, "inputs": inputs or [], "analog": analog or {}})


def replace_in_file(ctx: ToolContext, path: str, old_str: str, new_str: str) -> dict:
    try:
        p = _safe_path(ctx.workdir, path)
        if not old_str:
            return {"ok": False, "error": "old_str must not be empty"}
        text = p.read_text(encoding="utf-8")
        n = text.count(old_str)
        if n == 0:
            return {"ok": False, "error": "old_str not found. Read the file and copy the text exactly."}
        if n > 1:
            return {"ok": False,
                    "error": f"old_str appears {n} times. Include more surrounding text so it is unique."}
        p.write_text(text.replace(old_str, new_str, 1), encoding="utf-8")
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def search_library(ctx: ToolContext, query: str) -> dict:
    if not LIB_TEXT_RE.match(query):
        return {"ok": False, "error": "Invalid query. Use plain words, e.g. 'DHT'."}
    r, err = _run_cli(["lib", "search", query, "--format", "json"])
    if r is None:
        return {"ok": False, "error": err}
    if r.returncode != 0:
        return {"ok": False, "error": (r.stdout + r.stderr).strip()[:MAX_OUTPUT]}
    try:
        libs = json.loads(r.stdout).get("libraries", [])
    except (json.JSONDecodeError, AttributeError):
        return {"ok": False, "error": "Could not parse search output: " + r.stdout[:500]}
    results = []
    for lib in libs[:MAX_SEARCH_RESULTS]:
        name = lib.get("name")
        if not name:
            continue
        latest = lib.get("latest") or {}
        ctx.seen_libs.add(name)
        results.append({
            "name": name,
            "version": latest.get("version"),
            "author": latest.get("author"),
            "summary": latest.get("sentence"),
        })
    return {"ok": True, "results": results}


def install_library(ctx: ToolContext, name: str) -> dict:
    if not ctx.allow_install:
        return {"ok": False, "error": "Library installs are disabled for this run."}
    if not LIB_TEXT_RE.match(name) or name not in ctx.seen_libs:
        return {"ok": False,
                "error": "Only libraries returned by search_library can be installed. Search first."}
    if ctx.installs_left <= 0:
        return {"ok": False, "error": "Install limit reached for this run."}
    ctx.installs_left -= 1
    r, err = _run_cli(["lib", "install", name], timeout=180)
    if r is None:
        return {"ok": False, "error": err}
    out = (r.stdout + r.stderr).strip()
    ok = r.returncode == 0
    if ok:
        ctx.installed.append(name)
    return {"ok": ok, "output": out[:MAX_OUTPUT]}


_BASE_SCHEMAS = [
    {
        "name": "compile_sketch",
        "description": "Compile the sketch with arduino-cli. Returns ok and the compiler output.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "read_file",
        "description": "Read a file in the sketch folder.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "lint_sketch",
        "description": ("Check the sketch for common Arduino bugs that compile fine but misbehave "
                        "(for example Serial never started, or a pin written without pinMode). "
                        "Call it after the sketch compiles. ok=true means no findings."),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "replace_in_file",
        "description": ("Replace one exact piece of text in a file with new text. old_str must "
                        "appear exactly once. Prefer this over write_file for small fixes."),
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "old_str": {"type": "string"},
                           "new_str": {"type": "string"}},
            "required": ["path", "old_str", "new_str"],
        },
    },
    {
        "name": "write_file",
        "description": "Overwrite a file in the sketch folder with the full new content.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    },
]

_LIB_SCHEMAS = [
    {
        "name": "search_library",
        "description": ("Search the official Arduino Library Manager index. Use this when the "
                        "compiler says a header file is missing. Returns library names."),
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Plain-word search, e.g. 'DHT'"}},
            "required": ["query"],
        },
    },
    {
        "name": "install_library",
        "description": ("Install a library. The name must exactly match one returned by "
                        "search_library. Limited to a few installs per run."),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
]


_SIM_SCHEMA = {
    "name": "simulate_sketch",
    "description": ("Run the compiled sketch on an emulated Arduino Uno for a few simulated seconds and report what it "
                    "did: the text sent over Serial, and for each digital pin the transitions, time high/low, duty cycle "
                    "and period. Use it to check behaviour that compiling cannot show (an LED that never lights, a wrong "
                    "blink rate, missing Serial output). Press buttons with inputs=[{pin, level, at_ms}] and set analog "
                    "voltages with analog={'A0': 2.5}. I2C and SPI devices are not simulated."),
    "input_schema": {
        "type": "object",
        "properties": {
            "seconds": {"type": "number", "description": "Simulated seconds, 0.1 to 20 (default 3)"},
            "inputs": {"type": "array", "items": {"type": "object", "properties": {
                "pin": {"type": "integer"}, "level": {"type": "integer", "description": "0 or 1"},
                "at_ms": {"type": "number"}}, "required": ["pin", "level", "at_ms"]}},
            "analog": {"type": "object", "additionalProperties": {"type": "number"},
                       "description": "Volts (0-5) per analog pin, e.g. {'A0': 2.5}"},
        },
    },
}


def tool_schemas(allow_install: bool, with_simulator: bool = False) -> list:
    return _BASE_SCHEMAS + (_LIB_SCHEMAS if allow_install else []) + ([_SIM_SCHEMA] if with_simulator else [])


def run_tool(name: str, args: dict, ctx: ToolContext) -> dict:
    try:
        if name == "compile_sketch":
            return compile_sketch(ctx)
        if name == "read_file":
            return read_file(ctx, args["path"])
        if name == "lint_sketch":
            return lint_sketch(ctx)
        if ctx.can_simulate and name == "simulate_sketch":
            return simulate_sketch(ctx, args.get("seconds", 3), args.get("inputs"), args.get("analog"))
        if name == "replace_in_file":
            return replace_in_file(ctx, args["path"], args["old_str"], args["new_str"])
        if name == "write_file":
            return write_file(ctx, args["path"], args["content"])
        if ctx.allow_install and name == "search_library":
            return search_library(ctx, args["query"])
        if ctx.allow_install and name == "install_library":
            return install_library(ctx, args["name"])
    except KeyError as e:
        return {"ok": False, "error": f"Missing argument: {e}"}
    except Exception as e:  # a tool bug must never crash the agent loop
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return {"ok": False, "error": f"Unknown or unavailable tool: {name}"}
