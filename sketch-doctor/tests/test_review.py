from sketch_doctor.review import change_report

ORIGINAL = "\n".join(f"line {i}" for i in range(20)) + "\n"


def test_identical_code_has_no_changes_or_warnings():
    assert change_report(ORIGINAL, ORIGINAL) == {"removed": 0, "added": 0, "similarity": 1.0, "warnings": []}


def test_small_fix_has_no_warnings():
    r = change_report(ORIGINAL, ORIGINAL.replace("line 3", "line 3;"))
    assert (r["added"], r["removed"]) == (1, 1) and r["warnings"] == []


def test_deleting_most_of_the_code_is_flagged():
    r = change_report(ORIGINAL, "line 0\nline 1\n")
    assert r["removed"] == 18 and r["warnings"]


def test_rewriting_everything_is_flagged():
    assert change_report(ORIGINAL, "completely\ndifferent\ncode\n" * 7)["warnings"]
