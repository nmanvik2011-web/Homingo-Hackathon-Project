import pytest

from sketch_doctor import cli

BROKEN = "void setup() {\n"
FIXED = "void setup() {}\nvoid loop() {}\n"


@pytest.fixture
def sketch_dir(tmp_path):
    d = tmp_path / "blink"
    d.mkdir()
    (d / "blink.ino").write_text(BROKEN, encoding="utf-8")
    return d


def stub_agent(fixed=True, edit=True):
    def stub(work, fqbn, hint, max_steps, allow_install):
        if edit:
            (work / "blink.ino").write_text(FIXED, encoding="utf-8")
        return {"fixed": fixed, "steps": 2, "summary": "Closed the brace.", "installed": [],
                "tokens": {"input": 10, "output": 5}}
    return stub


def test_exit_code_reflects_the_result(sketch_dir, monkeypatch):
    monkeypatch.setattr(cli, "run_agent", stub_agent(fixed=True))
    assert cli.main([str(sketch_dir)]) == 0
    monkeypatch.setattr(cli, "run_agent", stub_agent(fixed=False))
    assert cli.main([str(sketch_dir)]) == 1


def test_original_is_untouched_and_the_diff_is_printed(sketch_dir, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_agent", stub_agent())
    cli.main([str(sketch_dir)])
    out = capsys.readouterr().out
    assert (sketch_dir / "blink.ino").read_text(encoding="utf-8") == BROKEN
    assert "+void loop() {}" in out and "Fixed: True" in out and "Tokens: 15" in out


def test_unchanged_sketch_says_so(sketch_dir, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_agent", stub_agent(edit=False))
    cli.main([str(sketch_dir)])
    assert "No changes were made" in capsys.readouterr().out


def test_accepts_the_path_to_the_ino_file(sketch_dir, monkeypatch):
    monkeypatch.setattr(cli, "run_agent", stub_agent())
    assert cli.main([str(sketch_dir / "blink.ino")]) == 0


def test_rejects_missing_folders_and_folders_without_ino(tmp_path):
    with pytest.raises(SystemExit) as e:
        cli.main([str(tmp_path / "nope")])
    assert "Not a sketch folder" in str(e.value)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SystemExit) as e:
        cli.main([str(empty)])
    assert "No .ino file" in str(e.value)


def test_work_folder_is_named_after_the_main_ino(tmp_path, monkeypatch):
    odd = tmp_path / "my folder"
    odd.mkdir()
    (odd / "blink.ino").write_text(BROKEN, encoding="utf-8")
    seen = []

    def stub(work, *a):
        seen.append(work.name)
        return {"fixed": True, "steps": 0, "summary": "", "installed": []}

    monkeypatch.setattr(cli, "run_agent", stub)
    cli.main([str(odd)])
    assert seen == ["blink"]  # arduino-cli needs folder name == .ino name


def test_output_folder_receives_the_fix_and_must_be_empty(sketch_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "run_agent", stub_agent())
    out = tmp_path / "fixed"
    assert cli.main([str(sketch_dir), "--output", str(out)]) == 0
    assert (out / "blink.ino").read_text(encoding="utf-8") == FIXED
    calls = []
    monkeypatch.setattr(cli, "run_agent", lambda *a: calls.append(1))
    assert cli.main([str(sketch_dir), "--output", str(out)]) == 2 and calls == []  # fails before any API use


def test_agent_errors_give_a_friendly_message(sketch_dir, monkeypatch, capsys):
    def boom(*a):
        raise RuntimeError("no key")

    monkeypatch.setattr(cli, "run_agent", boom)
    assert cli.main([str(sketch_dir)]) == 2
    err = capsys.readouterr().err
    assert "no key" in err and "ANTHROPIC_API_KEY" in err
