"""Preflight check. Run: python -m sketch_doctor.check [--fqbn arduino:avr:uno] [--no-ping]

Confirms that your setup works: arduino-cli and the board core, your API key (with
one tiny test request), a known-good compile, and that every example sketch behaves
as designed (compile-error sketches fail to compile; runtime_* sketches compile but
trigger lint findings)."""
import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from anthropic import Anthropic

from .agent import MODEL
from .lint import lint
from .simulate import available as sim_available
from .simulate import check_expectations
from .tools import ToolContext, _run_cli, simulate_sketch

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def compile_dir(src: Path, fqbn: str):
    """Compile a copy of src. Returns (ok, first error line or last output line)."""
    work = Path(tempfile.mkdtemp()) / src.name
    shutil.copytree(src, work)
    r, err = _run_cli(["compile", "--fqbn", fqbn, str(work)], timeout=300)
    shutil.rmtree(work.parent, ignore_errors=True)
    if r is None:
        return None, err
    out = (r.stdout + r.stderr).strip()
    lines = out.splitlines()
    errors = [l for l in lines if "error" in l.lower()]
    msg = errors[0] if errors else (lines[-1] if lines else "")
    return r.returncode == 0, msg[:160]


def behaviour_problems(src: Path, fqbn: str, expect: dict):
    """Simulate an example and compare it with its expect.json. Returns (simulated ok, problems)."""
    tmp = Path(tempfile.mkdtemp())
    work = tmp / src.name
    shutil.copytree(src, work, ignore=shutil.ignore_patterns("hint.txt", "expect.json"))
    try:
        sim = simulate_sketch(ToolContext(workdir=work, fqbn=fqbn), **expect.get("simulate", {}))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not sim.get("ok"):
        return False, [sim.get("error", "simulation failed")]
    return True, check_expectations(sim, expect)


def ping_model():
    """One tiny request, so a bad key or model name shows up now and not as 18 failed runs."""
    try:
        Anthropic(max_retries=1).messages.create(
            model=MODEL, max_tokens=8, messages=[{"role": "user", "content": "Reply with OK."}])
    except Exception as e:  # any failure: bad key, unknown model, no network
        return False, f"{type(e).__name__}: {str(e)[:150]}"
    return True, ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check your Sketch Doctor setup.")
    ap.add_argument("--fqbn", default="arduino:avr:uno")
    ap.add_argument("--no-ping", action="store_true", help="Skip the tiny test request to the model")
    args = ap.parse_args(argv)
    problems = 0

    def report(ok, text):
        nonlocal problems
        print(("[ OK ] " if ok else "[FAIL] ") + text)
        if not ok:
            problems += 1

    r, err = _run_cli(["version"])
    if r is None or r.returncode != 0:
        report(False, "arduino-cli: " + (err or "could not run it"))
        return 1  # nothing else can work
    report(True, "arduino-cli: " + (r.stdout.strip().splitlines() or [""])[0])

    platform = ":".join(args.fqbn.split(":")[:2])
    r, _ = _run_cli(["core", "list"])
    core_ok = r is not None and platform in r.stdout
    report(core_ok, f"core {platform} installed"
           + ("" if core_ok else f"  -> run: arduino-cli core install {platform}"))

    key_set = bool(os.environ.get("ANTHROPIC_API_KEY"))
    report(key_set, "ANTHROPIC_API_KEY is set (value not shown)")
    if key_set and not args.no_ping:
        ok, err = ping_model()
        report(ok, f"model {MODEL} answers a test request" if ok else f"model request failed: {err}")

    tmp = Path(tempfile.mkdtemp())
    good = tmp / "good_sketch"
    good.mkdir()
    (good / "good_sketch.ino").write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
    ok, msg = compile_dir(good, args.fqbn)
    shutil.rmtree(tmp, ignore_errors=True)
    report(ok is True, "known-good sketch compiles" + ("" if ok else f": {msg}"))
    if ok is not True:
        print("\nFix the setup above first; the example checks would be meaningless.")
        return 1

    print("\nExamples: compile-error sketches should FAIL to compile; runtime_* sketches compile but")
    print("trigger lint findings; behavior_* sketches compile, lint clean, and misbehave in the simulator.")
    unexpected = []
    for src in sorted(p for p in EXAMPLES.iterdir() if p.is_dir()):
        ok, msg = compile_dir(src, args.fqbn)
        if src.name.startswith("runtime_"):
            text = (src / f"{src.name}.ino").read_text(encoding="utf-8")
            rules = sorted({f["rule"] for f in lint(text, args.fqbn)})
            if ok is True and rules:
                print(f"[ OK ] {src.name}: compiles, lint: {', '.join(rules)}")
            else:
                unexpected.append(src.name)
                print(f"[WARN] {src.name}: expected to compile with lint findings "
                      f"(compiles={ok}, findings={', '.join(rules) or 'none'})")
        elif src.name.startswith("behavior_"):
            text = (src / f"{src.name}.ino").read_text(encoding="utf-8")
            rules = sorted({f["rule"] for f in lint(text, args.fqbn)})
            if ok is not True or rules:
                unexpected.append(src.name)
                print(f"[WARN] {src.name}: expected to compile and lint clean "
                      f"(compiles={ok}, findings={', '.join(rules) or 'none'})")
            elif not sim_available(args.fqbn):
                print(f"[ OK ] {src.name}: compiles, lint clean (behaviour not checked: simulator not installed)")
            else:
                expect = json.loads((src / "expect.json").read_text(encoding="utf-8"))
                simulated, issues = behaviour_problems(src, args.fqbn, expect)  # not "problems": that counts setup failures
                if simulated and issues:
                    print(f"[ OK ] {src.name}: compiles, lint clean, behaves wrongly: {issues[0][:70]}")
                else:
                    unexpected.append(src.name)
                    print(f"[WARN] {src.name}: " + ("the simulation failed: " + issues[0][:70] if not simulated
                                                    else "behaves as expected, so it is not broken"))
        elif ok is False:
            print(f"[ OK ] {src.name}: {msg}")
        else:
            unexpected.append(src.name)
            print(f"[WARN] {src.name}: compiles on this machine" + (f" ({msg})" if ok is None else ""))
    if unexpected:
        print("\nUnexpected results: " + ", ".join(unexpected))
        print("Library sketches compile if that library is already installed; "
              "uninstall it with: arduino-cli lib uninstall \"<name>\"")
    print("\nSetup problems: " + str(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
