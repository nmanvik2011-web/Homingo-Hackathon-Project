import sys

from sketch_doctor import eval as eval_module


def make_examples(tmp_path, *names):
    for name in names:
        (tmp_path / "examples" / name).mkdir(parents=True)
    return tmp_path / "examples"


def run_eval(monkeypatch, examples, out, *extra):
    monkeypatch.setattr(sys, "argv", ["eval", "--examples", str(examples), "--output", str(out), *extra])
    eval_module.main()
    return out.read_text(encoding="utf-8")


def test_repeated_runs_are_summarised(tmp_path, monkeypatch):
    calls = {"n": 0}

    def stub(work, fqbn, max_steps=8, allow_install=False, log=None, on_event=None):
        calls["n"] += 1
        return {"fixed": calls["n"] % 2 == 1, "steps": 4, "summary": "", "installed": []}

    monkeypatch.setattr(eval_module, "run_agent", stub)
    table = run_eval(monkeypatch, make_examples(tmp_path, "alpha", "gamma", "runtime_beta"),
                     tmp_path / "RESULTS.md", "--runs", "2")
    assert calls["n"] == 6  # 3 sketches x 2 runs
    assert "| alpha | 1/2 |" in table and "| gamma | 1/2 |" in table
    assert "3 of 6 runs fixed (50%); 0 of 3 sketches fixed in every run." in table


def test_only_filters_by_name(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(eval_module, "run_agent", lambda work, *a, **k: calls.append(work.name) or
                        {"fixed": True, "steps": 2, "summary": "", "installed": ["Some Lib"],
                         "tokens": {"input": 1000, "output": 500}})
    table = run_eval(monkeypatch, make_examples(tmp_path, "alpha", "runtime_beta"),
                     tmp_path / "RESULTS.md", "--only", "runtime_")
    assert calls == ["runtime_beta"] and "alpha" not in table and "Some Lib" in table and "1,500" in table


def test_agent_exceptions_count_as_failures(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no key")

    monkeypatch.setattr(eval_module, "run_agent", boom)
    table = run_eval(monkeypatch, make_examples(tmp_path, "alpha"), tmp_path / "RESULTS.md")
    assert "| alpha | 0/1 |" in table


def test_failed_runs_are_listed_with_reason_and_tool_trace(tmp_path, monkeypatch):
    def stub(work, fqbn, max_steps=8, allow_install=False, log=None, on_event=None):
        on_event({"type": "tool", "step": 1, "name": "compile_sketch", "ok": False, "detail": "x"})
        on_event({"type": "tool", "step": 2, "name": "lint_sketch", "ok": True, "detail": "no findings"})
        return {"fixed": False, "steps": 2, "summary": "Stopped: reached the step limit.", "installed": []}

    monkeypatch.setattr(eval_module, "run_agent", stub)
    table = run_eval(monkeypatch, make_examples(tmp_path, "alpha"), tmp_path / "RESULTS.md")
    assert "### Failed runs" in table and "Stopped: reached the step limit." in table
    assert "`compile_sketch! > lint_sketch`" in table


def test_hint_and_expectations_reach_the_agent_but_not_its_work_folder(tmp_path, monkeypatch):
    examples = make_examples(tmp_path, "behavior_x")
    folder = examples / "behavior_x"
    (folder / "behavior_x.ino").write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
    (folder / "hint.txt").write_text("It is too slow.\n", encoding="utf-8")
    (folder / "expect.json").write_text('{"pins": {"13": {"transitions": [1, 5]}}}', encoding="utf-8")
    seen = {}

    def stub(work, fqbn, max_steps=8, allow_install=False, log=None, on_event=None, hint="", expect=None):
        seen.update(hint=hint, expect=expect, files=sorted(p.name for p in work.iterdir()))
        return {"fixed": True, "steps": 1, "summary": "", "installed": []}

    monkeypatch.setattr(eval_module, "run_agent", stub)
    run_eval(monkeypatch, examples, tmp_path / "RESULTS.md")
    assert seen["hint"] == "It is too slow." and seen["expect"] == {"pins": {"13": {"transitions": [1, 5]}}}
    assert seen["files"] == ["behavior_x.ino"]  # the answer key stays out of the agent's reach
