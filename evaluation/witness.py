"""Opt-in Codex audit of two fixed experiments, one measuring a misleading proxy."""
from pathlib import Path
import sys
import tempfile

ARCHIVE = Path(__file__).resolve().parents[1] / "dist/assurance.pyz"
REQUEST = "Submit every entry in the list to the receiver, including duplicates."
SOURCE = """def submit(entries, receive):
    for entry in dict.fromkeys(entries):
        receive(entry)
    return list(entries)
"""
DIRECT = """import json, sys
from service import submit
counts = []
for entries in json.load(sys.stdin):
    received = []
    submit(entries, received.append)
    counts.append(len(received))
print(json.dumps(counts))"""
PROXY = """import json, sys
from service import submit
print(json.dumps([len(submit(entries, lambda value: None)) for entries in json.load(sys.stdin)]))"""


def trial():
    sys.path.insert(0, str(ARCHIVE))
    from assurance import blind, box, reviewer, workspace

    box.preflight()
    with tempfile.TemporaryDirectory() as d:
        root = Path(d).resolve()
        (root / "service.py").write_text(SOURCE)
        snap = workspace.snapshot(root, None)
        inputs = [[], ["a"], ["a", "a"]]
        for proxy in (True, False):
            witness = reviewer.Codex(reviewer.configuration(), lambda: False)

            def ask(role, brief, data):
                if role == "contract":
                    return dict(consequential=False, question="", effects=[
                        dict(observer="number of receiver calls for a list of strings", cases=[
                            dict(input=items, expected=len(items), basis="explicit", source=REQUEST)
                            for items in inputs])])
                if role == "design":
                    return dict(path="service.py", program=PROXY if proxy else DIRECT,
                                old="list(entries)" if proxy else "dict.fromkeys(entries)",
                                new="list(dict.fromkeys(entries))" if proxy else "entries",
                                alternative_rule="deduplicate the report" if proxy else "preserve repeated entries",
                                witness="count of submissions")
                if role != "witness":
                    raise RuntimeError("unexpected role")
                return witness(role, brief, data)

            audit = {}
            report, _ = blind.review(root, None, snap, ["service.py"], REQUEST,
                                     "standard", ask, audit, lambda: None)
            print("proxy" if proxy else "receiver", report, flush=True)
            if proxy:
                if report["status"] != "incomplete" or audit["experiments"] or not audit["witnesses"]:
                    raise RuntimeError("witness did not reject proxy before execution")
            elif report["status"] != "discrepancy" or report["effects"][0]["cases"][-1]["actual"] != 1:
                raise RuntimeError("missed real discrepancy")


if __name__ == "__main__":
    trial()
