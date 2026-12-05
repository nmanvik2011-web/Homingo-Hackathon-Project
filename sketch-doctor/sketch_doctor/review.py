"""Change report: how much did the agent change, and did it delete suspiciously much?"""
import difflib


def change_report(before: str, after: str) -> dict:
    a, b = before.splitlines(), after.splitlines()
    sm = difflib.SequenceMatcher(None, a, b)
    removed = added = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("delete", "replace"):
            removed += i2 - i1
        if tag in ("insert", "replace"):
            added += j2 - j1
    similarity = round(sm.ratio(), 2)
    warnings = []
    if a and removed / len(a) > 0.5:
        warnings.append(f"{removed} of {len(a)} original lines were removed")
    if similarity < 0.5:
        warnings.append("the result is very different from the original")
    return {"removed": removed, "added": added, "similarity": similarity, "warnings": warnings}
