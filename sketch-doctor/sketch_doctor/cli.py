"""Fix a broken Arduino sketch from the command line.

Usage: python -m sketch_doctor.cli examples/broken_blink [--fqbn arduino:avr:uno] [--output fixed/]

Exit code: 0 = fixed, 1 = not fixed, 2 = could not run (bad input or setup)."""
import argparse
import difflib
import shutil
import sys
import tempfile
from pathlib import Path

from .agent import SOURCE_SUFFIXES, run_agent
from .review import change_report


def find_sketch_dir(path: Path) -> Path:
    """Accept a sketch folder, or the path to its .ino file."""
    path = path.resolve()
    if path.is_file() and path.suffix == ".ino":
        path = path.parent
    if not path.is_dir():
        raise SystemExit(f"Not a sketch folder: {path}")
    if not list(path.glob("*.ino")):
        raise SystemExit(f"No .ino file found in {path}")
    return path


def prepare_workdir(src: Path) -> Path:
    """Copy the sketch to a temp folder named after its main .ino (arduino-cli requires that)."""
    inos = sorted(src.glob("*.ino"))
    name = inos[0].stem if len(inos) == 1 else src.name
    work = Path(tempfile.mkdtemp()) / name
    shutil.copytree(src, work)  # never edit the original
    return work


def _source_files(folder: Path) -> set:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*")
            if p.is_file() and p.suffix in SOURCE_SUFFIXES}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def show_changes(src: Path, work: Path) -> None:
    changed = False
    for name in sorted(_source_files(src) | _source_files(work)):
        before, after = _read(src / name), _read(work / name)
        if before == after:
            continue
        changed = True
        print("".join(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                           f"a/{name}", f"b/{name}")))
        rep = change_report(before, after)
        print(f"{name}: +{rep['added']} / -{rep['removed']} lines, {int(rep['similarity'] * 100)}% similar")
        for w in rep["warnings"]:
            print(f"WARNING: {w}. Review the diff carefully.")
    if not changed:
        print("No changes were made to the sketch.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Fix a broken Arduino sketch with an AI agent.")
    ap.add_argument("sketch_dir", type=Path, help="Sketch folder (or the path to its .ino file)")
    ap.add_argument("--fqbn", default="arduino:avr:uno")
    ap.add_argument("--hint", default="", help="Extra info, e.g. serial output or symptoms")
    ap.add_argument("--max-steps", type=int, default=8)
    ap.add_argument("--allow-install", action="store_true",
                    help="Let the agent search for and install missing libraries (max 3)")
    ap.add_argument("--output", type=Path, help="Save the fixed sketch to this (new or empty) folder")
    args = ap.parse_args(argv)

    src = find_sketch_dir(args.sketch_dir)
    if args.output and args.output.exists() and any(args.output.iterdir()):
        print(f"Error: {args.output} already exists and is not empty.", file=sys.stderr)
        return 2
    work = prepare_workdir(src)

    try:
        result = run_agent(work, args.fqbn, args.hint, args.max_steps, args.allow_install)
    except Exception as e:  # missing API key, no network, arduino-cli problems, ...
        print(f"Error: {e}", file=sys.stderr)
        print("Check that ANTHROPIC_API_KEY is set and arduino-cli is installed "
              "(run: python -m sketch_doctor.check).", file=sys.stderr)
        return 2

    show_changes(src, work)
    tokens = sum((result.get("tokens") or {}).values())
    print(f"\nFixed: {result['fixed']}  |  Steps: {result['steps']}  |  Tokens: {tokens}")
    if result["installed"]:
        print("Installed libraries: " + ", ".join(result["installed"]))
    print(result["summary"])
    if args.output:
        shutil.copytree(work, args.output, dirs_exist_ok=True)
        print(f"\nFixed sketch saved to: {args.output}")
    else:
        print(f"\nFixed copy is in: {work}")
    return 0 if result["fixed"] else 1


if __name__ == "__main__":
    sys.exit(main())
