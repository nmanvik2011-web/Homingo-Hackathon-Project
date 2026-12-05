import json
import subprocess

import pytest

from sketch_doctor import tools
from sketch_doctor.tools import ToolContext, run_tool, tool_schemas

SEARCH_JSON = json.dumps({"libraries": [
    {"name": "DHT sensor library", "latest": {"version": "1.4.6", "author": "Adafruit", "sentence": "DHT sensors"}},
    {"name": "Adafruit Unified Sensor", "latest": {"version": "1.1.14", "author": "Adafruit", "sentence": "Required"}},
]})


def cp(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(workdir=tmp_path, fqbn="arduino:avr:uno", allow_install=True)


def test_file_tools_stay_inside_workdir(ctx):
    assert run_tool("write_file", {"path": "a.ino", "content": "x"}, ctx)["ok"]
    assert run_tool("read_file", {"path": "a.ino"}, ctx)["content"] == "x"
    assert not run_tool("read_file", {"path": "../outside.txt"}, ctx)["ok"]
    assert not run_tool("write_file", {"path": "../outside.txt", "content": "x"}, ctx)["ok"]


def test_missing_argument_is_reported_not_raised(ctx):
    assert not run_tool("read_file", {}, ctx)["ok"]


def test_schema_gating():
    extra = {t["name"] for t in tool_schemas(True)} - {t["name"] for t in tool_schemas(False)}
    assert extra == {"search_library", "install_library"}


def test_library_tools_unavailable_when_installs_disabled(tmp_path):
    ctx = ToolContext(workdir=tmp_path, fqbn="arduino:avr:uno", allow_install=False)
    assert not run_tool("search_library", {"query": "DHT"}, ctx)["ok"]
    assert not run_tool("install_library", {"name": "DHT sensor library"}, ctx)["ok"]


def test_search_parses_results_and_remembers_names(ctx, monkeypatch):
    monkeypatch.setattr(tools, "_run_cli", lambda args, timeout=120: (cp(SEARCH_JSON), ""))
    out = run_tool("search_library", {"query": "DHT"}, ctx)
    assert out["ok"] and out["results"][0]["name"] == "DHT sensor library"
    assert ctx.seen_libs == {"DHT sensor library", "Adafruit Unified Sensor"}


@pytest.mark.parametrize("bad", ["--help", "-x", "", "a" * 200])
def test_search_rejects_flag_like_or_bad_queries(ctx, bad):
    assert not run_tool("search_library", {"query": bad}, ctx)["ok"]


def test_install_only_after_search_and_with_limit(ctx, monkeypatch):
    calls = []

    def fake(args, timeout=120):
        calls.append(args)
        return (cp(SEARCH_JSON) if args[:2] == ["lib", "search"] else cp("Installed")), ""

    monkeypatch.setattr(tools, "_run_cli", fake)
    assert not run_tool("install_library", {"name": "DHT sensor library"}, ctx)["ok"]  # not searched yet
    run_tool("search_library", {"query": "DHT"}, ctx)
    assert not run_tool("install_library", {"name": "--git-url"}, ctx)["ok"]
    assert not run_tool("install_library", {"name": "Unknown Lib"}, ctx)["ok"]
    assert run_tool("install_library", {"name": "DHT sensor library"}, ctx)["ok"]
    assert ctx.installed == ["DHT sensor library"]
    for _ in range(tools.MAX_INSTALLS):
        run_tool("install_library", {"name": "Adafruit Unified Sensor"}, ctx)
    assert not run_tool("install_library", {"name": "DHT sensor library"}, ctx)["ok"]  # limit reached
    installs = [a for a in calls if a[:2] == ["lib", "install"]]
    assert installs and all(a[2] in ctx.seen_libs for a in installs)


def test_compile_output_is_truncated_and_failure_flagged(ctx, monkeypatch):
    monkeypatch.setattr(tools, "_run_cli", lambda args, timeout=120: (cp("x" * 9000, returncode=1), ""))
    out = run_tool("compile_sketch", {}, ctx)
    assert out["ok"] is False and len(out["output"]) == tools.MAX_OUTPUT


def test_missing_cli_is_reported(ctx, monkeypatch):
    monkeypatch.setattr(tools.shutil, "which", lambda _: None)
    out = run_tool("compile_sketch", {}, ctx)
    assert not out["ok"] and "not found" in out["output"]


def test_replace_in_file_requires_exactly_one_match(ctx):
    run_tool("write_file", {"path": "a.ino", "content": "int x = 1;\nint y = 1;\n"}, ctx)

    def replace(old, new):
        return run_tool("replace_in_file", {"path": "a.ino", "old_str": old, "new_str": new}, ctx)

    assert not replace("= 1", "= 2")["ok"]      # matches twice
    assert not replace("zzz", "q")["ok"]        # matches nothing
    assert not replace("", "q")["ok"]           # empty
    assert run_tool("read_file", {"path": "a.ino"}, ctx)["content"] == "int x = 1;\nint y = 1;\n"
    assert replace("x = 1", "x = 2")["ok"]
    assert run_tool("read_file", {"path": "a.ino"}, ctx)["content"] == "int x = 2;\nint y = 1;\n"
    assert not run_tool("replace_in_file", {"path": "../a.ino", "old_str": "x", "new_str": "y"}, ctx)["ok"]


def test_non_ascii_sketch_roundtrips_as_utf8(ctx):
    src = "// temperature in \u00b0C, delay in \u00b5s\n"
    assert run_tool("write_file", {"path": "a.ino", "content": src}, ctx)["ok"]
    assert (ctx.workdir / "a.ino").read_bytes() == src.encode("utf-8")
    assert run_tool("read_file", {"path": "a.ino"}, ctx)["content"] == src


def test_cli_output_is_decoded_as_utf8_without_crashing(monkeypatch):
    seen = {}
    monkeypatch.setattr(tools.shutil, "which", lambda _: "/usr/bin/arduino-cli")

    def fake_run(cmd, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(tools.subprocess, "run", fake_run)
    tools._run_cli(["version"])
    assert seen["encoding"] == "utf-8" and seen["errors"] == "replace"


def test_lint_tool_reports_and_clears_findings(ctx):
    sketch = ctx.workdir / "s.ino"
    sketch.write_text("void loop() { Serial.println(1); }\n", encoding="utf-8")
    out = run_tool("lint_sketch", {}, ctx)
    assert out["ok"] is False and out["findings"][0]["rule"] == "serial-not-begun"
    sketch.write_text("void setup() { Serial.begin(9600); }\nvoid loop() { Serial.println(1); }\n", encoding="utf-8")
    assert run_tool("lint_sketch", {}, ctx)["ok"] is True


def test_lint_tool_without_ino_file(ctx):
    assert not run_tool("lint_sketch", {}, ctx)["ok"]


def test_lint_tool_uses_headers_as_context(ctx):
    (ctx.workdir / "s.ino").write_text("void setup() {}\nvoid loop() { Serial.println(1); }\n", encoding="utf-8")
    (ctx.workdir / "config.h").write_text("void init() { Serial.begin(9600); }\n", encoding="utf-8")
    assert run_tool("lint_sketch", {}, ctx)["ok"] is True


def test_read_file_truncates_very_large_files(ctx):
    (ctx.workdir / "big.ino").write_text("x" * (tools.MAX_READ_CHARS + 10), encoding="utf-8")
    out = run_tool("read_file", {"path": "big.ino"}, ctx)
    assert out["ok"] and out["truncated"] and len(out["content"]) == tools.MAX_READ_CHARS


def test_write_file_creates_missing_subfolders_but_never_escapes(ctx):
    assert run_tool("write_file", {"path": "src/util.h", "content": "// hi\n"}, ctx)["ok"]
    assert (ctx.workdir / "src" / "util.h").read_text(encoding="utf-8") == "// hi\n"
    assert not run_tool("write_file", {"path": "../x.h", "content": "x"}, ctx)["ok"]


def test_a_crashing_tool_returns_an_error_instead_of_raising(ctx, monkeypatch):
    monkeypatch.setattr(tools, "compile_sketch", lambda c: 1 / 0)
    out = run_tool("compile_sketch", {}, ctx)
    assert out["ok"] is False and "ZeroDivisionError" in out["error"]


def test_lint_tolerates_files_that_are_not_valid_utf8(ctx):
    (ctx.workdir / "s.ino").write_bytes(
        b"// caf\xe9\nvoid setup() { Serial.begin(9600); }\nvoid loop() { Serial.println(1); }\n")
    assert run_tool("lint_sketch", {}, ctx)["ok"] is True


def test_the_simulator_tool_is_offered_only_when_available(ctx):
    assert "simulate_sketch" not in {t["name"] for t in tools.tool_schemas(False, False)}
    assert "simulate_sketch" in {t["name"] for t in tools.tool_schemas(False, True)}
    ctx.can_simulate = False
    assert run_tool("simulate_sketch", {}, ctx)["ok"] is False
    assert "not available" in tools.simulate_sketch(ctx)["error"]
