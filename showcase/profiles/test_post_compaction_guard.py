#!/usr/bin/env python3
"""Unit and subprocess protocol tests for post_compaction_guard.py."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import post_compaction_guard as guard  # noqa: E402

SCRIPT_PATH = Path(__file__).resolve().parent / "post_compaction_guard.py"


class PostCompactionGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.artifact_dir = self.root / "brain" / "conv-1"
        self.logs_dir = self.artifact_dir / ".system_generated" / "logs"
        self.logs_dir.mkdir(parents=True)
        self.transcript = self.logs_dir / "transcript.jsonl"
        (self.artifact_dir / "implementation_plan.md").write_text("# Plan\n", encoding="utf-8")

        self.skills_root = self.root / "skills"
        for name in ("no-shortcuts", "build-whole-feature", "completion-audit"):
            d = self.skills_root / name
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: test\n---\n\n# Skill {name}\nRule for {name}.\n",
                encoding="utf-8",
            )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write_steps(self, steps: list[dict]) -> None:
        with self.transcript.open("w", encoding="utf-8") as handle:
            for item in steps:
                handle.write(json.dumps(item) + "\n")

    def payload(self, invocation_num: int = 0) -> dict:
        return {
            "conversationId": "conv-1",
            "workspacePaths": [str(self.root)],
            "transcriptPath": str(self.transcript),
            "artifactDirectoryPath": str(self.artifact_dir),
            "modelName": "auto",
            "lastUserInput": "continue",
            "hookEventName": "PreInvocation",
            "cwd": str(self.root),
            "invocationNum": invocation_num,
            "initialNumSteps": 10,
        }

    def test_no_checkpoint_returns_empty_object(self) -> None:
        self.write_steps(
            [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE"},
            ]
        )
        self.assertEqual(guard.handle_payload(self.payload(), skills_root=self.skills_root), {})

    def test_fires_once_immediately_after_checkpoint_even_mid_turn(self) -> None:
        self.write_steps(
            [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE"},
                {"step_index": 2, "source": "SYSTEM", "type": "CHECKPOINT", "content": "# Resuming"},
            ]
        )
        first = guard.handle_payload(self.payload(invocation_num=3), skills_root=self.skills_root)
        self.assertEqual(set(first.keys()), {"injectSteps", "terminationBehavior"})
        self.assertEqual(first["terminationBehavior"], "")
        self.assertEqual(len(first["injectSteps"]), 1)
        msg = first["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("CHECKPOINT step 2", msg)
        self.assertIn("implementation_plan.md", msg)
        self.assertIn("Skill no-shortcuts", msg)
        self.assertIn("Skill build-whole-feature", msg)
        self.assertIn("Skill completion-audit", msg)

        # Second invocation in the same post-compaction turn must NOT spam again
        second = guard.handle_payload(self.payload(invocation_num=4), skills_root=self.skills_root)
        self.assertEqual(second, {})

    def test_historical_checkpoint_with_subsequent_planner_response_does_not_fire(self) -> None:
        self.write_steps(
            [
                {"step_index": 10, "source": "SYSTEM", "type": "CHECKPOINT"},
                {"step_index": 11, "source": "MODEL", "type": "PLANNER_RESPONSE"},
                {"step_index": 12, "source": "USER_EXPLICIT", "type": "USER_INPUT"},
            ]
        )
        self.assertEqual(guard.handle_payload(self.payload(), skills_root=self.skills_root), {})

    def test_second_compaction_later_in_same_session_fires_again(self) -> None:
        steps = [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT"},
            {"step_index": 1, "source": "SYSTEM", "type": "CHECKPOINT"},
        ]
        self.write_steps(steps)
        first = guard.handle_payload(self.payload(), skills_root=self.skills_root)
        self.assertIn("injectSteps", first)

        steps.extend(
            [
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE"},
                {"step_index": 3, "source": "USER_EXPLICIT", "type": "USER_INPUT"},
                {"step_index": 4, "source": "SYSTEM", "type": "CHECKPOINT"},
            ]
        )
        self.write_steps(steps)
        second = guard.handle_payload(self.payload(), skills_root=self.skills_root)
        self.assertIn("injectSteps", second)
        self.assertIn("CHECKPOINT step 4", second["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_subprocess_cli_handles_malformed_input_fail_open(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH)],
            input="not-json",
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout), {})


if __name__ == "__main__":
    unittest.main()
