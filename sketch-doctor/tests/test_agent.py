import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from sketch_doctor import agent, tools

FIXED = "void setup() {}\nvoid loop() {}\n"


def tool_use(i, name, **inp):
    return NS(type="tool_use", id=i, name=name, input=inp)


def text(t):
    return NS(type="text", text=t)


class FakeClient:
    """Plays back scripted model responses; repeats the last one if it runs out."""
    script = []
    last_kwargs = {}

    def __init__(self, **kwargs):
        self.i = 0
        self.messages = self

    def create(self, **kwargs):
        FakeClient.last_kwargs = kwargs
        r = self.script[min(self.i, len(self.script) - 1)]
        self.i += 1
        return NS(content=r, usage=NS(input_tokens=100, output_tokens=20))


@pytest.fixture(autouse=True)
def fake_env(monkeypatch):
    """Fake model, and a fake compiler that passes once the sketch has a loop()."""
    monkeypatch.setattr(agent, "Anthropic", FakeClient)

    def fake_cli(args, timeout=120):
        ok = "loop" in (Path(args[-1]) / "blink.ino").read_text()
        return subprocess.CompletedProcess([], 0 if ok else 1, "", "ok" if ok else "error: expected '}'"), ""

    monkeypatch.setattr(tools, "_run_cli", fake_cli)


@pytest.fixture
def sketch(tmp_path):
    d = tmp_path / "blink"
    d.mkdir()
    (d / "blink.ino").write_text("void setup() {\n")
    return d


def test_fixes_sketch_and_emits_events(sketch):
    FakeClient.script = [
        [text("Compiling."), tool_use("1", "compile_sketch")],
        [tool_use("2", "write_file", path="blink.ino", content=FIXED)],
        [tool_use("3", "compile_sketch")],
        [text("Closed the brace.")],
    ]
    events = []
    res = agent.run_agent(sketch, "arduino:avr:uno", on_event=events.append, log=lambda *_: None)
    assert res["fixed"] and res["steps"] == 4 and res["summary"] == "Closed the brace."
    assert [e["type"] for e in events] == ["tool", "note", "tool", "tool", "tool", "tool"]
    assert events[0]["name"] == "initial_check" and events[0]["ok"] is False
    assert res["tokens"] == {"input": 400, "output": 80}
    assert events[-1]["name"] == "final_check" and events[-1]["ok"] is True
    assert events[2]["ok"] is False and "error" in events[2]["detail"]
    assert (sketch / "blink.ino").read_text() == FIXED


def test_fixed_reflects_the_final_files_not_the_agents_last_tool_result(sketch):
    FakeClient.script = [
        [tool_use("1", "write_file", path="blink.ino", content=FIXED)],
        [tool_use("2", "compile_sketch")],
        [tool_use("3", "write_file", path="blink.ino", content=FIXED + "// tweak\n")],
        [text("Done.")],
    ]
    res = agent.run_agent(sketch, "arduino:avr:uno", log=lambda *_: None)
    assert res["fixed"] is True  # the harness re-verified the final files itself


def test_claiming_success_without_fixing_is_not_fixed(sketch):
    FakeClient.script = [[text("All fixed!")]]
    events = []
    res = agent.run_agent(sketch, "arduino:avr:uno", on_event=events.append, log=lambda *_: None)
    assert res["fixed"] is False and "Final check failed" in res["summary"]
    assert events[-1]["name"] == "final_check" and events[-1]["ok"] is False
    assert res["final_check"]["compiles"] is False


def test_stops_at_step_limit(sketch):
    FakeClient.script = [[tool_use("1", "compile_sketch")]]
    res = agent.run_agent(sketch, "arduino:avr:uno", max_steps=3, log=lambda *_: None)
    assert not res["fixed"] and res["steps"] == 3 and "step limit" in res["summary"]


def test_library_tools_only_offered_when_installs_allowed(sketch):
    FakeClient.script = [[text("nothing to do")]]
    for allow in (False, True):
        agent.run_agent(sketch, "arduino:avr:uno", allow_install=allow, log=lambda *_: None)
        names = {t["name"] for t in FakeClient.last_kwargs["tools"]}
        assert ("search_library" in names) is allow


def test_agent_can_fix_with_replace_in_file(sketch):
    FakeClient.script = [
        [tool_use("1", "replace_in_file", path="blink.ino", old_str="void setup() {\n", new_str=FIXED)],
        [tool_use("2", "compile_sketch")],
        [text("Closed the brace.")],
    ]
    res = agent.run_agent(sketch, "arduino:avr:uno", log=lambda *_: None)
    assert res["fixed"] and (sketch / "blink.ino").read_text() == FIXED


LINT_BAD = "void setup() {}\nvoid loop() { Serial.println(1); }\n"
LINT_GOOD = "void setup() { Serial.begin(9600); }\nvoid loop() { Serial.println(1); }\n"


def test_unresolved_lint_findings_mean_not_fixed(sketch):
    (sketch / "blink.ino").write_text(LINT_BAD, encoding="utf-8")
    FakeClient.script = [[tool_use("1", "compile_sketch")], [tool_use("2", "lint_sketch")], [text("Stopping.")]]
    assert agent.run_agent(sketch, "arduino:avr:uno", log=lambda *_: None)["fixed"] is False


def test_fixing_lint_findings_counts_as_fixed(sketch):
    (sketch / "blink.ino").write_text(LINT_BAD, encoding="utf-8")
    FakeClient.script = [
        [tool_use("1", "compile_sketch")], [tool_use("2", "lint_sketch")],
        [tool_use("3", "write_file", path="blink.ino", content=LINT_GOOD)],
        [tool_use("4", "compile_sketch")], [tool_use("5", "lint_sketch")],
        [text("Added Serial.begin().")],
    ]
    events = []
    res = agent.run_agent(sketch, "arduino:avr:uno", on_event=events.append, log=lambda *_: None)
    lint_details = [e["detail"] for e in events if e["type"] == "tool" and e["name"] == "lint_sketch"]
    assert res["fixed"] is True
    assert lint_details[0].startswith("1 finding") and lint_details[1] == "no findings"


def test_skipping_lint_does_not_hide_runtime_bugs(sketch):
    (sketch / "blink.ino").write_text(LINT_BAD, encoding="utf-8")  # compiles, but Serial is never started
    FakeClient.script = [[tool_use("1", "compile_sketch")], [text("It compiles, so it is fine.")]]
    res = agent.run_agent(sketch, "arduino:avr:uno", log=lambda *_: None)
    assert res["fixed"] is False and res["final_check"]["lint_findings"] == 1


def test_first_prompt_contains_files_and_initial_results(sketch):
    FakeClient.script = [[text("nothing")]]
    agent.run_agent(sketch, "arduino:avr:uno", log=lambda *_: None)
    prompt = FakeClient.last_kwargs["messages"][0]["content"]
    assert "--- blink.ino ---" in prompt and "void setup() {" in prompt
    assert "--- compile result ---" in prompt and "error: expected" in prompt
    assert "--- lint result ---" in prompt


def test_sketch_that_is_already_fine_never_calls_the_model(sketch, monkeypatch):
    (sketch / "blink.ino").write_text(FIXED, encoding="utf-8")

    class NoModel:
        def __init__(self, **kwargs):
            raise AssertionError("the model must not be created for a sketch that is already fine")

    monkeypatch.setattr(agent, "Anthropic", NoModel)
    events = []
    res = agent.run_agent(sketch, "arduino:avr:uno", on_event=events.append, log=lambda *_: None)
    assert res["fixed"] is True and res["steps"] == 0 and "nothing to fix" in res["summary"]
    assert res["tokens"] == {"input": 0, "output": 0}
    assert [e["name"] for e in events] == ["initial_check"] and events[0]["ok"] is True


def test_a_hint_still_reaches_the_model_when_the_sketch_looks_fine(sketch):
    (sketch / "blink.ino").write_text(FIXED, encoding="utf-8")
    FakeClient.script = [[text("Looks fine to me.")]]
    res = agent.run_agent(sketch, "arduino:avr:uno", hint="LED never turns on", log=lambda *_: None)
    assert res["steps"] == 1 and "LED never turns on" in FakeClient.last_kwargs["messages"][0]["content"]


def test_expected_behaviour_must_hold_for_a_fix_to_count(sketch, monkeypatch):
    (sketch / "blink.ino").write_text(FIXED, encoding="utf-8")  # compiles and lints clean
    monkeypatch.setattr(agent, "simulate_sketch", lambda ctx, **spec: {"ok": True, "serial": "", "pins": {}})
    FakeClient.script = [[text("Looks right.")]]
    events = []
    res = agent.run_agent(sketch, "arduino:avr:uno", hint="the LED never blinks", on_event=events.append,
                          expect={"pins": {"13": {"transitions": [2, 10]}}}, log=lambda *_: None)
    assert res["fixed"] is False and res["final_check"]["behaviour_problems"]
    assert events[-1]["name"] == "final_check" and events[-1]["detail"].startswith("behaviour:")


def test_behaviour_that_matches_counts_as_fixed(sketch, monkeypatch):
    (sketch / "blink.ino").write_text(FIXED, encoding="utf-8")
    monkeypatch.setattr(agent, "simulate_sketch", lambda ctx, **spec: {"ok": True, "serial": "",
                                                                       "pins": {"13": {"transitions": 5}}})
    FakeClient.script = [[text("Fixed.")]]
    res = agent.run_agent(sketch, "arduino:avr:uno", hint="the LED never blinks",
                          expect={"pins": {"13": {"transitions": [2, 10]}}}, log=lambda *_: None)
    assert res["fixed"] is True and res["final_check"]["behaviour_problems"] == []


def test_expectations_switch_off_the_already_fine_shortcut(sketch, monkeypatch):
    (sketch / "blink.ino").write_text(FIXED, encoding="utf-8")
    monkeypatch.setattr(agent, "simulate_sketch", lambda ctx, **spec: {"ok": True, "serial": "", "pins": {}})
    FakeClient.script = [[text("done")]]
    res = agent.run_agent(sketch, "arduino:avr:uno", expect={"serial_contains": ["x"]}, log=lambda *_: None)
    assert res["steps"] == 1  # the model was called even though compile and lint were clean


def test_the_simulator_tool_reaches_the_model_only_when_available(sketch, monkeypatch):
    FakeClient.script = [[text("nothing")]]
    for available in (True, False):
        monkeypatch.setattr(tools.simulate, "available", lambda fqbn, a=available: a)
        agent.run_agent(sketch, "arduino:avr:uno", log=lambda *_: None)
        assert ("simulate_sketch" in {t["name"] for t in FakeClient.last_kwargs["tools"]}) is available
