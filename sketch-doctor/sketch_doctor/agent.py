"""The agent loop: model picks a tool, we run it, feed the result back, repeat."""
import json
import os
from pathlib import Path

from anthropic import Anthropic

from .simulate import check_expectations
from .tools import ToolContext, compile_sketch, lint_sketch, run_tool, simulate_sketch, tool_schemas

MODEL = os.environ.get("SKETCH_DOCTOR_MODEL", "claude-sonnet-5-5")
MAX_TOKENS = int(os.environ.get("SKETCH_DOCTOR_MAX_TOKENS", "8000"))  # room to rewrite long sketches
MAX_FILE_CHARS = 20_000
SOURCE_SUFFIXES = {".ino", ".h", ".hpp", ".c", ".cc", ".cpp"}

SYSTEM = """You are Sketch Doctor, an expert at fixing Arduino sketches.
Workflow: the first message shows the sketch files and the results of compiling and
linting them. Diagnose the problems, fix the code, then compile again. Repeat until
it compiles. Prefer replace_in_file for small edits; use write_file only for big
rewrites. Make the smallest change that fixes each problem and keep the author's
intent and style. Never delete working code or features just to make the build
pass; if the only way to compile is to remove functionality, explain that instead.

Missing libraries: if the compiler reports a missing header file, first check
whether it is a typo or a missing include of a library that ships with the
board. If it really is a third-party library, and search_library and
install_library are available, search for it, install the best exact match,
and compile again. Never guess a library name; only use names returned by
search_library. If those tools are not available, tell the user which library
to install instead of guessing.

Runtime bugs: once the sketch compiles, call lint_sketch. It finds bugs that
compile fine but misbehave (for example Serial used without Serial.begin, or a
pin written without pinMode). Fix each finding with a minimal edit, then
compile and lint again. Do not invent problems the tools did not report.

Behaviour: if simulate_sketch is available and the user describes a symptom (an
LED that never lights, a wrong blink rate, missing or repeated Serial output),
simulate before you change anything to see what the board really does, then
again after your fix to confirm the symptom is gone. The simulation shows what
the board does, not what the user intended, so rely on their description for
the intent. Use inputs to press buttons and analog to set sensor voltages.

When it compiles and lints clean (and behaves as described, if you checked),
reply with a short plain-language explanation of what was wrong and what you
changed. If you cannot fix it, say why."""

NOTHING_TO_FIX = ("The sketch already compiles and passes the lint checks, so there is nothing to fix. "
                  "If it still misbehaves, describe the problem as a hint and I'll take another look.")


def _detail(name, args, out):
    if name == "compile_sketch":
        if out.get("ok"):
            return "compiled successfully"
        lines = [l for l in out.get("output", "").splitlines() if "error" in l.lower()]
        return (lines[0] if lines else out.get("output", ""))[:200]
    if name in ("read_file", "write_file", "replace_in_file"):
        return args.get("path", "")
    if name == "lint_sketch":
        found = out.get("findings", [])
        return "no findings" if not found else f"{len(found)} finding(s); first: {found[0]['message']}"[:200]
    if name == "simulate_sketch":
        if not out.get("ok"):
            return out.get("error", "simulation failed")[:200]
        pins = ", ".join(f"pin {p}: {r['transitions']} changes" for p, r in list(out.get("pins", {}).items())[:5])
        return f"{len(out.get('serial', ''))} Serial characters; {pins or 'no pin changes'}"[:200]
    if name == "search_library":
        return f"query: {args.get('query', '')}"
    if name == "install_library":
        return args.get("name", "")
    return ""


def _check_detail(compiled, linted, problems=()):
    if not compiled.get("ok"):
        return _detail("compile_sketch", {}, compiled)
    if linted.get("findings"):
        return _detail("lint_sketch", {}, linted)
    if not linted.get("ok"):
        return linted.get("error", "lint could not run")
    if problems:
        return "behaviour: " + problems[0]
    return "compiles and lint is clean"


def _initial_report(workdir: Path, compiled: dict, linted: dict) -> str:
    parts = []
    for p in sorted(workdir.iterdir()):
        if p.is_file() and p.suffix in SOURCE_SUFFIXES:
            text = p.read_text(encoding="utf-8", errors="replace")[:MAX_FILE_CHARS]
            parts.append(f"--- {p.name} ---\n{text}")
    parts.append("--- compile result ---\n" + ("OK" if compiled.get("ok") else compiled.get("output", "")))
    findings = linted.get("findings", [])
    parts.append("--- lint result ---\n" + (json.dumps(findings) if findings else "no findings"))
    return "\n\n".join(parts)


def run_agent(workdir: Path, fqbn: str, hint: str = "", max_steps: int = 8,
              allow_install: bool = False, log=print, on_event=None, expect: dict = None) -> dict:
    """expect (used by the evaluation): the behaviour the finished sketch must show in the simulator."""
    ctx = ToolContext(workdir=workdir, fqbn=fqbn, allow_install=allow_install)
    tokens = {"input": 0, "output": 0}

    def emit(**ev):
        if on_event:
            on_event(ev)

    def verdict(steps, summary, compiled, linted, problems=()):
        ok = bool(compiled.get("ok")) and linted.get("ok") is True and not problems
        if not ok:
            summary = f"{summary}\n\n[Final check failed: {_check_detail(compiled, linted, problems)}]".strip()
        return {"fixed": ok, "steps": steps, "summary": summary, "installed": list(ctx.installed),
                "final_check": {"compiles": bool(compiled.get("ok")),
                                "lint_findings": len(linted.get("findings", [])),
                                "behaviour_problems": list(problems)},
                "tokens": dict(tokens)}

    def finish(steps, summary):
        """Verify the final files ourselves: 'fixed' never rests on what the model claims."""
        compiled, linted = compile_sketch(ctx), lint_sketch(ctx)
        problems = []
        if expect and compiled.get("ok") and linted.get("ok") is True:
            sim = simulate_sketch(ctx, **expect.get("simulate", {}))
            problems = check_expectations(sim, expect) if sim.get("ok") else [sim.get("error", "simulation failed")]
        detail = _check_detail(compiled, linted, problems)
        ok = bool(compiled.get("ok")) and linted.get("ok") is True and not problems
        emit(type="tool", step=steps, name="final_check", ok=ok, detail=detail)
        log(f"[final check] ok={ok}: {detail}")
        return verdict(steps, summary, compiled, linted, problems)

    # Look at the sketch once before involving the model: it saves steps, and a sketch
    # that is already fine is returned untouched.
    compiled, linted = compile_sketch(ctx), lint_sketch(ctx)
    detail = _check_detail(compiled, linted)
    start_ok = bool(compiled.get("ok")) and linted.get("ok") is True
    emit(type="tool", step=0, name="initial_check", ok=start_ok, detail=detail)
    log(f"[initial check] ok={start_ok}: {detail}")
    if start_ok and not hint and not expect:
        return verdict(0, NOTHING_TO_FIX, compiled, linted)

    client = Anthropic(max_retries=5)  # ride out brief rate limits and overloads
    schemas = tool_schemas(allow_install, ctx.can_simulate)
    prompt = f"Fix this Arduino sketch. Board: {fqbn}.\n\n" + _initial_report(workdir, compiled, linted)
    if hint:
        prompt += f"\n\nExtra info from the user: {hint}"
    messages = [{"role": "user", "content": prompt}]

    for step in range(1, max_steps + 1):
        resp = client.messages.create(
            model=MODEL, max_tokens=MAX_TOKENS, system=SYSTEM,
            tools=schemas, messages=messages,
        )
        usage = getattr(resp, "usage", None)
        if usage:
            tokens["input"] += getattr(usage, "input_tokens", 0) or 0
            tokens["output"] += getattr(usage, "output_tokens", 0) or 0
        messages.append({"role": "assistant", "content": resp.content})

        tool_uses = [b for b in resp.content if b.type == "tool_use"]
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        if not tool_uses:
            return finish(step, text)
        if text:
            emit(type="note", step=step, text=text)

        results = []
        for tu in tool_uses:
            out = run_tool(tu.name, tu.input, ctx)
            log(f"[step {step}] {tu.name} -> ok={out.get('ok')}")
            emit(type="tool", step=step, name=tu.name, ok=out.get("ok"),
                 detail=_detail(tu.name, tu.input, out))
            results.append({
                "type": "tool_result",
                "tool_use_id": tu.id,
                "content": json.dumps(out),
            })
        messages.append({"role": "user", "content": results})

    return finish(max_steps, "Stopped: reached the step limit.")
