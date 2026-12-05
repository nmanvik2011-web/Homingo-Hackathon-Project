import subprocess
from pathlib import Path

import pytest

from sketch_doctor import check


class FakeAnthropic:
    calls = 0
    fail = False

    def __init__(self, **kwargs):
        self.messages = self

    def create(self, **kwargs):
        FakeAnthropic.calls += 1
        if FakeAnthropic.fail:
            raise RuntimeError("401 invalid x-api-key")
        return object()


def cli_result(rc=0, out="", err=""):
    return subprocess.CompletedProcess([], rc, out, err), ""


def fake_cli(compile_ok):
    def run(args, timeout=120):
        if args[0] == "version":
            return cli_result(out="arduino-cli  Version: 1.0.0")
        if args[:2] == ["core", "list"]:
            return cli_result(out="arduino:avr 1.8.6")
        ok = compile_ok(Path(args[-1]).name)
        return cli_result(0 if ok else 1, err="" if ok else "error: broken")
    return run


@pytest.fixture(autouse=True)
def env(monkeypatch):
    FakeAnthropic.calls, FakeAnthropic.fail = 0, False
    monkeypatch.setattr(check, "Anthropic", FakeAnthropic)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(check, "_run_cli", fake_cli(lambda name: name == "good_sketch" or name.startswith(("runtime_", "behavior_"))))
    monkeypatch.setattr(check, "sim_available", lambda fqbn: False)  # do not depend on this machine


def test_everything_fine(capsys):
    assert check.main([]) == 0
    out = capsys.readouterr().out
    assert "[ OK ] model" in out and "Setup problems: 0" in out and "[WARN]" not in out
    assert FakeAnthropic.calls == 1


def test_a_bad_key_or_model_is_reported(capsys):
    FakeAnthropic.fail = True
    assert check.main([]) == 1
    out = capsys.readouterr().out
    assert "[FAIL] model request failed" in out and "invalid x-api-key" in out


def test_no_ping_flag_skips_the_request():
    assert check.main(["--no-ping"]) == 0 and FakeAnthropic.calls == 0


def test_missing_key_is_reported_and_nothing_is_sent(monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert check.main([]) == 1
    assert "[FAIL] ANTHROPIC_API_KEY" in capsys.readouterr().out and FakeAnthropic.calls == 0


def test_examples_that_do_not_behave_as_designed_are_warned_about(monkeypatch, capsys):
    monkeypatch.setattr(check, "_run_cli", fake_cli(lambda name: True))  # everything compiles
    assert check.main(["--no-ping"]) == 0  # warnings are not setup problems
    out = capsys.readouterr().out
    assert "[WARN] broken_blink: compiles on this machine" in out and "Unexpected results" in out


def test_missing_arduino_cli_stops_early(monkeypatch, capsys):
    monkeypatch.setattr(check, "_run_cli", lambda args, timeout=120: (None, "arduino-cli not found on PATH"))
    assert check.main([]) == 1
    assert "[FAIL] arduino-cli: arduino-cli not found" in capsys.readouterr().out


def test_behaviour_examples_are_checked_in_the_simulator(monkeypatch, capsys):
    monkeypatch.setattr(check, "sim_available", lambda fqbn: True)
    monkeypatch.setattr(check, "simulate_sketch", lambda ctx, **spec: {"ok": True, "serial": "", "pins": {}})
    assert check.main(["--no-ping"]) == 0
    out = capsys.readouterr().out
    assert "[ OK ] behavior_blink_too_fast: compiles, lint clean, behaves wrongly" in out and "[WARN]" not in out


def test_a_behaviour_example_that_behaves_correctly_is_not_broken(monkeypatch, capsys):
    monkeypatch.setattr(check, "sim_available", lambda fqbn: True)
    monkeypatch.setattr(check, "behaviour_problems", lambda src, fqbn, expect: (True, []))
    check.main(["--no-ping"])
    assert "behaves as expected, so it is not broken" in capsys.readouterr().out


def test_behaviour_is_skipped_politely_without_the_simulator(capsys):
    assert check.main(["--no-ping"]) == 0
    assert "behaviour not checked: simulator not installed" in capsys.readouterr().out
