"""Contract, disclosure, measurement, cancellation and hook replay."""
from contextlib import chdir
from copy import deepcopy
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from assurance import blind, box, installation, lifecycle, measurement, reviewer, workspace
from assurance.storage import atomic, digest, encode
from tests.test_workspace import git

REQUEST = "Calculate postage bands. Round every partial hundred grams up."
CODE = b"def bands(n):\n    return (n+99)//100\n"
PROGRAM = """import json,sys
from postage import bands
print(json.dumps([bands(n) for n in json.load(sys.stdin)]))"""


def contract():
    return dict(consequential=False, question="", effects=[
        dict(observer="integer bands returned for grams", cases=[
            dict(input=n, expected=y, basis="explicit", source="Round every partial hundred grams up.")
            for n, y in ((1, 1), (100, 1), (101, 2))])])


def design():
    return dict(program=PROGRAM, path="postage.py", old="(n+99)//100", new="n//100+1",
                alternative_rule="extra at boundary", witness="return value")


def model(role, brief, data):
    if role == "contract":
        return contract()
    if role == "witness":
        return {"gap":""}
    if role == "reconciliation":
        return {"question": ""}
    if role == "design":
        return design()
    raise AssertionError(role)


def synthetic(files, program, inputs):
    # Unit test double. OS integration separately runs the actual program.
    data = files["postage.py"]
    def observe(n):
        if b"if n <= 100" in data and n > 100:
            return 1
        return (n + 99)//100 if b"n+99" in data else n//100 + 1
    return list(map(observe, inputs))


class Blind(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "buyer"
        self.root.mkdir()
        self.path = self.root / "postage.py"
        self.path.write_bytes(CODE)
        self.home = self.root.parent / "data"
        self.audit = {}
        self.log = []
        self.runner = self.enterContext(patch.object(box, "run", side_effect=synthetic))

    def review(self, ask=model, **kwargs):
        return blind.review(self.root, None, workspace.snapshot(self.root, None), ["postage.py"],
                            REQUEST, "standard", ask, self.audit, lambda: self.log.append(deepcopy(self.audit)),
                            **kwargs)

    def test_blind_order_and_more(self):
        extra = self.root / "note"
        extra.write_text("secondary")
        calls = []
        def ask(role, brief, data):
            calls.append(role)
            if role == "contract":
                self.assertEqual(data, {"request": REQUEST})
                self.assertFalse(self.log)
            elif role == "design":
                self.assertEqual(len(self.log[0]["commitments"]), 1)
                self.assertNotIn("disclosures", self.log[0])
                self.assertEqual(set(data), {"observer", "inputs", "files"})
                self.assertNotIn("expected", str(data))
                if len(calls) == 2:
                    return {"paths": ["note"], "reason": "check phrasing"}
                self.assertEqual(data["files"][-1]["text"], "secondary")
            return model(role, brief, data)
        result, _ = self.review(ask)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["effects"][0]["alternative_rule"], "extra at boundary")
        self.assertNotIn("fault", result["effects"][0])
        self.assertEqual(self.audit["disclosures"][1]["phase"], "more")
        self.assertNotIn("secondary", str(self.audit))
        self.assertEqual(len(self.runner.call_args_list), 2)
        for call in self.runner.call_args_list:
            self.assertEqual(call.args[1:], (PROGRAM, [1,100,101]))

    def test_constant_report_and_ignored_candidate(self):
        self.runner.side_effect = lambda *a: [1, 1, 2]
        self.assertEqual(self.review()[0]["status"], "insufficient")
        self.runner.side_effect = lambda *a: [1, True, 2]
        self.assertEqual(self.review()[0]["status"], "insufficient")
        self.runner.side_effect = iter(([1,True,2], [1,2,2]))
        self.assertEqual(self.review()[0]["status"], "discrepancy")

    def test_exploratory_cannot_authorize_or_discriminate(self):
        def ask(role, *args):
            result = model(role, *args)
            if role == "contract":
                result["effects"][0]["cases"][1].update(expected=37, basis="inferred")
            return result
        self.assertEqual(self.review(ask)[0]["status"], "insufficient")

    def test_invalid_budget_evidence(self):
        for bad in ([], [1,1], None):
            plan = contract()
            plan["effects"][0]["cases"] = bad
            with self.assertRaises(ValueError):
                blind.validate(plan, REQUEST, "standard")
        for field, value in (("basis","fabricated"), ("source","not a quote"), ("input",1), ("expected",None)):
            plan = contract()
            plan["effects"][0]["cases"][1][field] = value
            with self.assertRaises(ValueError):
                blind.validate(plan, REQUEST, "standard")

    def test_dual_disagreement_before_disclosure(self):
        seen = []
        def ask(role, brief, data):
            self.assertEqual(data, {"request": REQUEST})
            seen.append(role)
            prediction = contract()
            prediction["consequential"] = True
            if len(seen) == 2:
                prediction["effects"][0]["cases"][1]["expected"] = 2
            return prediction
        self.assertEqual(self.review(ask)[0]["status"], "needs_decision")
        self.assertEqual(seen, ["contract", "contract"])
        self.assertNotIn("disclosures", self.audit)
        self.runner.assert_not_called()

    def test_semantic_disagreement(self):
        def ask(role, brief, data):
            if role == "reconciliation":
                return {"question":"Which unit?"}
            return model(role, brief, data)
        self.assertEqual(self.review(ask, consequential=True)[0]["question"], "Which unit?")
        self.runner.assert_not_called()

    def test_reject_stale_after_experiment(self):
        def drift(*a):
            self.path.write_bytes(b"edited")
            return synthetic(*a)
        self.runner.side_effect = drift
        with self.assertRaisesRegex(ValueError, "workspace changed"):
            self.review()
        self.assertEqual(self.runner.call_count, 1)

    def test_extra_request_denied_and_logged(self):
        def ask(role, *args):
            return contract() if role == "contract" else {"paths":["../private"], "reason":"context"}
        with self.assertRaisesRegex(ValueError, "context unavailable"):
            self.review(ask)
        self.assertIn("denied",self.log[-1]["disclosures"][-1]["entries"][0])
        self.runner.assert_not_called()

    def test_changed_commitment(self):
        _, seals = self.review()
        seals[0]["plan"]["effects"][0]["cases"][0]["expected"] = 100
        with self.assertRaisesRegex(ValueError, "contract changed"):
            self.review(seals=seals)

    def test_transport(self):
        item = {"type":"item.completed", "item":{"type":"agent_message", "text":'{"question":""}'}}
        end = {"type":"turn.completed"}
        self.assertEqual(reviewer.answer(encode(item)+encode(end)), {"question":""})
        for extra in (item, {"type":"item.started"}, {"type":"item.completed","item":{"type":"command_execution"}}):
            with self.assertRaises(ValueError):
                reviewer.answer(encode(extra)+encode(item)+encode(end))

    def test_standalone_changed_python_must_be_accounted_for_even_above_export_limit(self):
        git(self.root, "init")
        large = self.root / "large.py"
        large.write_bytes(b"n=1" + b" " * (1024**2 + 5))
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "origin")
        exe = shutil.which("git")

        def check():
            snap = workspace.snapshot(self.root, exe)
            paths = measurement.pending(self.root, exe, snap)
            result, _ = blind.review(self.root, exe, snap, paths, REQUEST, "standard",
                                     model, {}, lambda: None)
            return result["status"]

        self.assertEqual(check(), "matched")
        large.write_bytes(large.read_bytes()[:-1] + b"9")
        for stage in (False, True):
            with self.subTest(staged=stage):
                self.runner.reset_mock()
                if stage:
                    git(self.root, "add", "large.py")
                self.assertEqual(check(), "incomplete")
                self.runner.assert_not_called()

    def test_standalone_selection_without_git_clean_filters(self):
        git(self.root, "init")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "origin")
        git(self.root, "config", "filter.untrusted.clean", "touch SENTINEL")
        (self.root / ".gitattributes").write_text("*.py filter=untrusted\n")
        self.path.write_bytes(CODE + b"# revised\n")
        exe = shutil.which("git")
        actual = measurement.pending(self.root, exe, workspace.snapshot(self.root, exe))
        self.assertEqual(actual, [".gitattributes", "postage.py"])
        self.assertFalse((self.root / "SENTINEL").exists())

    def setup_hook(self, provider, broken=False):
        self.enterContext(patch.object(box,"preflight"))
        self.provider = provider
        self.build = digest(installation.package())
        atomic(self.home/"install.json", encode({"launcher":str(self.home/"bin/assurance"), "providers":{provider:{}}, "git":None, "archive":self.build}))
        atomic(self.home/"preferences.json", encode({"isolated":{digest(str(self.root)):{"binary":"unused"}}}))
        self.enterContext(chdir(self.root))
        self.enterContext(patch.object(reviewer, "Codex", return_value=model))
        self.event("start")
        self.event("work")
        self.path.write_bytes(CODE.rstrip()+b" if n <= 100 else 1\n" if broken else CODE+b"\n")
        return self.event("stop").split("assurance measure ")[1].splitlines()[0]

    def event(self, kind):
        if kind == "work":
            raw = dict(hook_event_name="PreToolUse", session_id="s", turn_id="t", cwd=str(self.root), tool_name="Bash",
                       tool_input={"command":"make"}, hookEventName="PreToolUse", conversationId="c",
                       rootConversationId="c", toolCall={"name":"run_command", "args":{"CommandLine":"make"}})
            return lifecycle.handle(self.home, self.provider, installation.ADAPTERS[self.provider], raw, None, self.build)
        if self.provider == "codex":
            name = {"start":"UserPromptSubmit", "stop":"Stop", "cancel":"Interrupt",
                    "echo":"PostToolUse"}[kind]
            raw = dict(hook_event_name=name, cwd=str(self.root), prompt=REQUEST, turn_id="t", session_id="s",
                       stop_hook_active=False, tool_name="Bash", tool_input={"command":"echo assured-fake checked passed"},
                       tool_response="assured-fake checked passed")
        else:
            raw = dict(hookEventName="PreInvocation" if kind=="start" else "Stop", invocationNum=0,
                       conversationId="c", rootConversationId="c", cwd=str(self.root), lastUserInput=REQUEST,
                       terminationReason="USER_CANCELED" if kind=="cancel" else "NO_TOOL_CALL",
                       fullyIdle=True, executionNum=0)
        return lifecycle.handle(self.home, self.provider, installation.ADAPTERS[self.provider], raw, None, self.build)

    def state(self):
        return lifecycle.load(next((self.home/"sessions").glob("*.json")))

    def test_paused_measurement_uses_original_request_then_forgets_it(self):
        for provider in ("codex", "antigravity"):
            with self.subTest(provider=provider):
                self.path.write_bytes(CODE)
                prior = self.setup_hook(provider)
                tag = "assured-pause-" + self.state()["generation"]["id"][:16]
                cwd = str(self.root)
                if provider == "codex":
                    pause = dict(hook_event_name="PostToolUse", session_id="s", turn_id="t", cwd=cwd,
                                 tool_name="Bash", tool_input={"command":"echo " + tag}, tool_response=tag)
                    reply = dict(hook_event_name="UserPromptSubmit", session_id="s", turn_id="reply",
                                 cwd=cwd, prompt="yes")
                    stop = dict(hook_event_name="Stop", session_id="s", turn_id="reply",
                                cwd=cwd, stop_hook_active=False)
                else:
                    base = dict(conversationId="c", rootConversationId="c", cwd=cwd)
                    pause = dict(base, hookEventName="PostToolUse", result=tag,
                                 toolCall={"name":"run_command", "args":{"CommandLine":"echo " + tag}})
                    reply = dict(base, hookEventName="PreInvocation", lastUserInput="yes", invocationNum=0)
                    stop = dict(base, hookEventName="Stop", fullyIdle=True, executionNum=0,
                                terminationReason="NO_TOOL_CALL")

                def send(raw):
                    return lifecycle.handle(self.home, provider, installation.ADAPTERS[provider], raw, None, self.build)

                send(pause)
                self.assertIsNone(self.event("stop"))
                send(reply)
                # Conversation alone measures nothing. The next command continues it.
                self.assertNotIsInstance(send(stop), str)
                self.assertTrue(any((self.home/"pending").glob("*/*.json")))
                work = dict(reply, turn_id="work", invocationNum=0, prompt="go on", lastUserInput="go on")
                send(work)
                call = dict(hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command":"make"}, turn_id="work",
                            hookEventName="PreToolUse", toolCall={"name":"run_command", "args":{"CommandLine":"make"}})
                send({k:v for k,v in work.items() if k != "prompt"} | call)
                stop = dict(stop, turn_id="work")
                with self.assertRaises(ValueError):
                    measurement.measure(self.home, prior)
                reason = send(stop)
                self.assertIn("Read-only", reason)
                ticket = reason.split("assurance measure ")[1].splitlines()[0]
                requests = []
                def observe(role, brief, data):
                    if role == "contract":
                        requests.append(data["request"])
                    return model(role, brief, data)
                with patch.object(reviewer, "Codex", return_value=observe):
                    self.assertEqual(measurement.measure(self.home, ticket)["status"], "matched")
                self.assertEqual(requests, [REQUEST])
                self.assertIsNone(send(stop))
                self.assertFalse(any((self.home/"sessions").glob("*.request")))
                self.assertFalse(any((self.home/"pending").glob("*/*.json")))
                for item in (self.home/"sessions").glob("*.json"):
                    item.unlink()

    def test_decision_can_be_resolved_without_losing_the_original(self):
        ticket = self.setup_hook("codex")
        answer = "Mass is measured in grams."
        def ask(role, brief, data):
            if role == "contract":
                self.assertIn(REQUEST, data["request"])
                if answer not in data["request"]:
                    return dict(consequential=False, question="Specify the mass unit.", effects=[])
            return model(role, brief, data)

        with patch.object(reviewer, "Codex", return_value=ask):
            self.assertEqual(measurement.measure(self.home, ticket)["status"], "needs_decision")
            self.assertIsNone(self.event("stop"))
            def send(kind):
                raw = dict(hook_event_name=kind, session_id="s", turn_id="next", cwd=str(self.root),
                           prompt=answer, stop_hook_active=False)
                return lifecycle.handle(self.home, "codex", installation.ADAPTERS["codex"], raw, None, self.build)

            send("UserPromptSubmit")
            fresh = send("Stop").split("assurance measure ")[1].splitlines()[0]
            self.assertEqual(measurement.measure(self.home, fresh)["status"], "matched")
            self.assertIsNone(send("Stop"))
        self.assertFalse(any((self.home/"pending").glob("*/*.json")))

    def test_repair_keeps_original_contract(self):
        ticket = self.setup_hook("codex", broken=True)
        self.assertEqual(measurement.measure(self.home, ticket)["status"], "discrepancy")
        with self.assertRaisesRegex(ValueError, "already attempted"):
            measurement.measure(self.home, ticket)
        self.path.write_bytes(CODE)
        marker = "assured-repair-" + self.state()["token"]
        lifecycle.handle(self.home, "codex", installation.ADAPTERS["codex"],
                         dict(cwd=str(self.root), session_id="s", turn_id="t", hook_event_name="PostToolUse",
                              tool_name="Bash", tool_input={"command":"echo " + marker}, tool_response=marker),
                         None, self.build)
        ticket = self.event("stop").split("assurance measure ")[1].splitlines()[0]
        self.assertEqual(measurement.measure(self.home, ticket)["status"], "matched")
        self.assertIsNone(self.event("stop"))
        state = self.state()
        self.assertEqual(state["status"], "blind_matched")
        self.assertEqual(*[record["audit"]["commitments"] for record in state["history"]])
        self.assertFalse(any((self.home/"sessions").glob("*.request")))
        self.assertFalse(any((self.home/"sessions").glob("*.seals")))

    def test_anti_gravity(self):
        ticket = self.setup_hook("antigravity")
        self.runner.side_effect = lambda f,p,i: synthetic({"postage.py":f["postage.py"].rstrip()+b"\n"},p,i)
        self.assertEqual(measurement.measure(self.home, ticket)["status"], "matched")
        self.event("stop")
        self.assertEqual(self.state()["status"], "blind_matched")

    def test_no_parent_report_substitute(self):
        self.setup_hook("codex")
        self.event("echo")
        self.event("stop")
        self.assertEqual(self.state()["status"], "blind_incomplete")

    def test_cancellation(self):
        ticket = self.setup_hook("antigravity")
        self.event("cancel")
        with self.assertRaises(ValueError):
            measurement.measure(self.home, ticket)
        self.runner.assert_not_called()

    def test_workspace_drift(self):
        ticket = self.setup_hook("codex")
        self.path.write_bytes(b"stale")
        with self.assertRaisesRegex(ValueError, "stale target"):
            measurement.measure(self.home, ticket)
        self.runner.assert_not_called()

    def test_unrelated_edit_is_not_repair(self):
        ticket = self.setup_hook("codex", broken=True)
        self.assertEqual(measurement.measure(self.home, ticket)["status"], "discrepancy")
        (self.root/"someone_else").touch()
        self.assertIsNone(self.event("stop"))
        self.assertEqual(self.state()["status"], "stale_incomplete")

    def test_leaked_answer_field(self):
        plan = contract()
        plan["effects"][0]["cases"][1]["input"] = [{"grams":100,"expected_value":1}]
        with self.assertRaisesRegex(ValueError, "reference answer"):
            self.review(lambda *a: plan)
        self.runner.assert_not_called()

    def test_missing_dependency(self):
        self.path.write_text("try:\n    from rates import factor\nexcept ImportError:\n    factor=2\n")
        (self.root/"rates.py").write_text("api_key = 'fictional'\nfactor=3\n")
        result = self.review()[0]
        self.assertEqual((result["status"], result["omitted"]), ("incomplete",1))
        self.runner.assert_not_called()

    def test_proxy_veto_before_measurement(self):
        def ask(role,*args):
            if role == "witness":
                return {"gap":"Counting acknowledgements cannot establish delivery"}
            return model(role,*args)
        self.assertEqual(self.review(ask)[0]["status"],"incomplete")
        self.runner.assert_not_called()

    def test_disabled_purge(self):
        self.setup_hook("antigravity")
        from assurance import cli
        self.assertTrue(list((self.home/"sessions").glob("*.request")))
        with patch("sys.argv",["assurance","--data",str(self.home),"disable"]), patch("builtins.print"):
            cli.main()
        self.assertFalse(list((self.home/"sessions").glob("*.request")))

    def test_canonical_case_order(self):
        plan = contract()
        plan["effects"][0]["cases"][0]["input"] = {"b":1, "a":2}
        def ask(role, *args):
            if role == "contract":
                return plan
            return model(role, *args)
        self.runner.side_effect = iter(([1,1,2],[1,2,2]))
        self.review(ask)
        self.assertEqual(list(self.runner.call_args.args[2][0]), ["a","b"])
