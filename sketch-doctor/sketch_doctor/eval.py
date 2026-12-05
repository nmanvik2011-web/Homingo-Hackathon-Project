"""Run the agent on the example sketches and print a results table.

Usage: python -m sketch_doctor.eval [--runs 3] [--only runtime_] [--allow-install]
"""
import argparse
import json
import shutil
import tempfile
import time
from pathlib import Path

from .agent import run_agent

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def trace(events) -> str:
    """Compact record of the tools the agent called ('!' = the tool reported a problem)."""
    return " > ".join(e["name"] + ("" if e.get("ok") else "!") for e in events if e["type"] == "tool") or "-"


def one_run(src: Path, fqbn: str, max_steps: int, allow_install: bool):
    work = Path(tempfile.mkdtemp()) / src.name
    # hint.txt and expect.json belong to the evaluation: the agent must not see the answer key.
    shutil.copytree(src, work, ignore=shutil.ignore_patterns("hint.txt", "expect.json"))
    extra = {}
    if (src / "hint.txt").exists():
        extra["hint"] = (src / "hint.txt").read_text(encoding="utf-8").strip()
    if (src / "expect.json").exists():
        extra["expect"] = json.loads((src / "expect.json").read_text(encoding="utf-8"))
    events = []
    start = time.time()
    try:
        res = run_agent(work, fqbn, max_steps=max_steps, allow_install=allow_install,
                        log=lambda *_: None, on_event=events.append, **extra)
    except Exception as e:  # keep going so one failure doesn't stop the whole evaluation
        res = {"fixed": False, "steps": 0, "summary": f"Error: {e}", "installed": []}
    shutil.rmtree(work.parent, ignore_errors=True)
    return res, time.time() - start, trace(events)


def main():
    ap = argparse.ArgumentParser(description="Evaluate Sketch Doctor on the examples folder.")
    ap.add_argument("--examples", type=Path, default=EXAMPLES)
    ap.add_argument("--fqbn", default="arduino:avr:uno")
    ap.add_argument("--max-steps", type=int, default=8)
    ap.add_argument("--runs", type=int, default=1, help="Runs per sketch (the model is not deterministic)")
    ap.add_argument("--only", default="", help="Only sketches whose name contains this text")
    ap.add_argument("--allow-install", action="store_true",
                    help="Allow library installs (changes your local Arduino libraries)")
    ap.add_argument("--output", type=Path, default=Path("RESULTS.md"))
    args = ap.parse_args()

    sketches = [p for p in sorted(args.examples.iterdir()) if p.is_dir() and args.only in p.name]
    if not sketches:
        print("No example sketches matched.")
        return
    rows, failures = [], []
    for src in sketches:
        results = [one_run(src, args.fqbn, args.max_steps, args.allow_install) for _ in range(args.runs)]
        fixed = sum(1 for r, _, _ in results if r["fixed"])
        steps = sum(r["steps"] for r, _, _ in results) / args.runs
        secs = sum(t for _, t, _ in results) / args.runs
        tokens = sum(sum((r.get("tokens") or {}).values()) for r, _, _ in results) / args.runs
        installed = ", ".join(sorted({n for r, _, _ in results for n in r["installed"]})) or "-"
        rows.append((src.name, fixed, steps, secs, tokens, installed))
        for i, (r, _, tr) in enumerate(results, 1):
            if not r["fixed"]:
                failures.append((src.name, i, " ".join(r["summary"].split())[:200], tr))
        print(f"{src.name}: fixed {fixed}/{args.runs}")

    lines = ["| Sketch | Fixed | Avg steps | Avg time (s) | Avg tokens | Installed |", "|---|---|---|---|---|---|"]
    for name, fixed, steps, secs, tokens, installed in rows:
        lines.append(f"| {name} | {fixed}/{args.runs} | {steps:.1f} | {secs:.1f} | {tokens:,.0f} | {installed} |")
    total_runs = len(rows) * args.runs
    total_fixed = sum(r[1] for r in rows)
    always = sum(1 for r in rows if r[1] == args.runs)
    lines.append(f"\n**{total_fixed} of {total_runs} runs fixed ({100 * total_fixed / total_runs:.0f}%); "
                 f"{always} of {len(rows)} sketches fixed in every run.**")
    if failures:
        lines.append("\n### Failed runs\n")
        for name, i, summary, tr in failures:
            lines.append(f"- **{name}** (run {i}/{args.runs}): {summary}  \n"
                         f"  tools: `{tr}` (`!` = the tool reported a problem)")
    table = "\n".join(lines)
    print("\n" + table)
    args.output.write_text(table + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
