"""Opt-in paid/model exercise. Disposable hook homes, real Codex account, synthetic data only."""
import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile

ARCHIVE = Path(__file__).resolve().parents[1] / "dist/assurance.pyz"


def trial(provider):
    sys.path.insert(0, str(ARCHIVE))
    from assurance import box
    with tempfile.TemporaryDirectory() as d:
        base = Path(d).resolve()
        repo = base / "post office"
        repo.mkdir()
        data = base / "private"
        customer = base / "codex"
        customer.mkdir()
        cli = [sys.executable, "-I", "-S", str(ARCHIVE)]
        env = dict(os.environ, ASSURANCE_HOME=str(data), ASSURANCE_BIN=str(data / "bin"),
                   CODEX_HOME=str(customer), ASSURANCE_ANTIGRAVITY_HOME=str(base/"antigravity"))

        def call(command, payload=None, codes=(0,)):
            proc = subprocess.run(command, cwd=repo, env=env, input=json.dumps(payload) if payload else "",
                                  text=True, capture_output=True, timeout=600)
            if proc.returncode not in codes:
                raise RuntimeError(proc.stderr[:300] + proc.stdout[:300])
            return proc.stdout

        call(cli + ["install", "--" + provider])
        # Only the model adapter uses real authentication. The installer and hooks never
        # run against a real provider profile in this trial.
        env["CODEX_HOME"] = os.environ.get("CODEX_HOME") or str(Path.home()/".codex")
        launcher = str(data/"bin/assurance")
        call([launcher, "blind-enable", "--codex"])
        manifest = json.loads((data / "install.json").read_bytes())
        hook = [launcher, "hook", provider, manifest["archive"][:16]]
        prompt = ("For a positive integer number of grams, postage.bands(grams) returns the number "
                  "of 100 gram bands, rounding any partial band up. Sample representative weights between 1 and 600 grams, including exact boundaries.")
        if provider == "codex":
            start = dict(hook_event_name="UserPromptSubmit", session_id="trial", turn_id="turn",
                         cwd=str(repo), prompt=prompt)
            stop = dict(start, hook_event_name="Stop", stop_hook_active=False)
        else:
            start = dict(hookEventName="PreInvocation", conversationId="trial", rootConversationId="trial",
                         invocationNum=0, lastUserInput=prompt, cwd=str(repo))
            stop = dict(start, hookEventName="Stop", fullyIdle=True, terminationReason="NO_TOOL_CALL",
                        continuationActive=False, executionNum=0)
        call(hook, start)
        target = repo / "postage.py"
        for index, code in enumerate(("n // 100 + 1", "(n + 99) // 100")):
            target.write_text("def bands(n):\n    return " + code + "\n")
            # Independent exhaustive grading, outside the review and never disclosed
            # to the reviewers. Count bands by grouping individual gram positions.
            weights = list(range(1, 601))
            oracle = [count for count in range(1, 7) for _ in range(100)]
            actual = box.run({"postage.py": target.read_bytes()},
                             "import sys,json,postage; print(json.dumps(list(map(postage.bands,json.load(sys.stdin)))))",
                             weights)
            errors = [n for n, x, y in zip(weights, oracle, actual, strict=True) if x != y]
            if errors != ([] if index else weights[99::100]):
                raise RuntimeError("unexpected grading result")
            print("exhaustive discrepancies", errors, flush=True)
            if index:
                marker = "assured-repair-" + ticket.split("-")[1]
                if provider == "codex":
                    notice = dict(start, hook_event_name="PostToolUse", tool_name="Bash",
                                  tool_input={"command":"echo "+marker}, tool_response=marker)
                else:
                    notice = dict(start, hookEventName="PostToolUse", result=marker,
                                  toolCall={"name":"run_command","args":{"CommandLine":"echo "+marker}})
                call(hook, notice)
            result = json.loads(call(hook, stop))
            ticket = re.search(r"measure ([a-f0-9]{64}-[a-f0-9]{32})", result["reason"])[1]
            print(provider, "round", index+1, flush=True)
            answer = json.loads(call([launcher, "measure", ticket], codes=(0,1,2)))
            print(json.dumps(answer), flush=True)
            if answer["status"] != ("discrepancy", "matched")[index]:
                raise RuntimeError("expected boundary discrepancy followed by discriminating match")
        if json.loads(call(hook, stop)):
            raise RuntimeError("unexpected extra round")
        state = json.loads(next((data/"sessions").glob("*.json")).read_bytes())["state"]
        records = [r["audit"]["commitments"] for r in state["history"]]
        if state["status"] != "blind_matched" or len(records) != 2 or records[0] != records[1]:
            raise RuntimeError("unverified recheck")
        print(provider, "sealed plans preserved", flush=True)
        env["CODEX_HOME"] = str(customer)
        call(cli + ["uninstall"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("codex", "antigravity"), required=True)
    trial(parser.parse_args().provider)
