#!/usr/bin/env python3
"""
Antigravity Global PreInvocation Hook: Post-Compaction Scope & Integrity Guard.

Detects whenever Antigravity writes a new SYSTEM CHECKPOINT (context compaction)
into transcript.jsonl before the model has produced any post-compaction
PLANNER_RESPONSE. Injects a one-time systemMessage containing:
  1. Active plan/artifact pointers from artifactDirectoryPath
  2. Mandatory full-scope audit instructions (never trust compaction summary
     "Steps 1..K done" claims for untouched coupled consumers)
  3. The full instructions of `no-shortcuts`, `build-whole-feature`, and
     `completion-audit` so all three skills are physically in context before
     the model's first post-compaction thought.

Strict output contract (PreInvocationHookResult protojson):
  - Idle / no new compaction: {}
  - Firing once per new CHECKPOINT:
      {"injectSteps": [{"systemMessage": {"systemMessage": "..."}}], "terminationBehavior": ""}
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

SKILLS_ROOT = Path.home() / ".gemini" / "config" / "skills"
TARGET_SKILLS = ("no-shortcuts", "build-whole-feature", "completion-audit")
FALLBACK_STATE_DIR = Path.home() / ".local" / "state" / "agy-post-compaction-guard"


def strip_frontmatter(markdown: str) -> str:
    if not markdown.startswith("---\n"):
        return markdown.strip()
    end = markdown.find("\n---\n", 4)
    if end == -1:
        return markdown.strip()
    return markdown[end + 5 :].strip()


def load_skill_bodies(skills_root: Path = SKILLS_ROOT) -> list[tuple[str, str]]:
    loaded: list[tuple[str, str]] = []
    for name in TARGET_SKILLS:
        skill_file = skills_root / name / "SKILL.md"
        try:
            text = skill_file.read_text(encoding="utf-8")
        except OSError:
            continue
        body = strip_frontmatter(text)
        if body:
            loaded.append((name, body))
    return loaded


def resolve_state_path(conversation_id: str, artifact_dir: str | None) -> Path:
    safe_id = hashlib.sha256((conversation_id or "default").encode("utf-8")).hexdigest()[:24]
    if artifact_dir:
        base = Path(artifact_dir) / "scratch"
    else:
        base = FALLBACK_STATE_DIR
    return base / f".post_compaction_guard_{safe_id}.json"


def read_state(state_path: Path) -> dict:
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state_atomic(state_path: Path, state: dict) -> None:
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(state_path.parent), prefix=".pcg_", suffix=".tmp")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, sort_keys=True)
            os.replace(tmp_name, state_path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    except OSError:
        pass


def scan_transcript(transcript_path: Path, prev_state: dict) -> tuple[int | None, bool, dict]:
    """
    Incrementally scans transcript.jsonl and returns:
      (latest_checkpoint_step, has_planner_response_after_checkpoint, updated_scan_state)
    """
    try:
        stat = transcript_path.stat()
    except OSError:
        return None, False, prev_state

    prev_offset = int(prev_state.get("scannedOffset", 0) or 0)
    latest_cp = prev_state.get("latestCheckpointStep")
    if not isinstance(latest_cp, int):
        latest_cp = None
    planner_after_cp = bool(prev_state.get("plannerAfterCheckpoint", False))

    if stat.st_size < prev_offset:
        prev_offset = 0
        latest_cp = None
        planner_after_cp = False

    new_offset = prev_offset
    try:
        with transcript_path.open("rb") as handle:
            handle.seek(prev_offset)
            while True:
                line_pos = handle.tell()
                raw = handle.readline()
                if not raw:
                    break
                if not raw.endswith(b"\n") and handle.tell() == stat.st_size:
                    # Wait for complete JSONL line if mid-write; keep offset before partial line.
                    try:
                        decoded_test = raw.decode("utf-8").strip()
                        json.loads(decoded_test)
                    except ValueError:
                        new_offset = line_pos
                        break
                new_offset = handle.tell()
                if b'"CHECKPOINT"' not in raw and b'"PLANNER_RESPONSE"' not in raw:
                    continue
                try:
                    entry = json.loads(raw.decode("utf-8"))
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                step_idx = entry.get("step_index")
                entry_type = entry.get("type")
                entry_source = entry.get("source")
                if entry_source == "SYSTEM" and entry_type == "CHECKPOINT" and isinstance(step_idx, int):
                    if latest_cp is None or step_idx >= latest_cp:
                        latest_cp = step_idx
                        planner_after_cp = False
                elif entry_type == "PLANNER_RESPONSE":
                    if latest_cp is not None and (not isinstance(step_idx, int) or step_idx > latest_cp):
                        planner_after_cp = True
    except OSError:
        return None, False, prev_state

    updated = dict(prev_state)
    updated["scannedOffset"] = new_offset
    updated["latestCheckpointStep"] = latest_cp
    updated["plannerAfterCheckpoint"] = planner_after_cp
    return latest_cp, planner_after_cp, updated


def discover_artifacts(artifact_dir: str | None) -> list[str]:
    if not artifact_dir:
        return []
    root = Path(artifact_dir)
    if not root.is_dir():
        return []
    found: list[str] = []
    try:
        for entry in sorted(root.iterdir()):
            if entry.is_file() and entry.suffix.lower() in {".md", ".json"} and not entry.name.startswith("."):
                found.append(str(entry))
    except OSError:
        return []
    return found[:12]


def build_injection_message(
    checkpoint_step: int,
    artifact_dir: str | None,
    skills_root: Path = SKILLS_ROOT,
) -> str:
    artifacts = discover_artifacts(artifact_dir)
    artifact_lines = (
        "\n".join(f"- {path}" for path in artifacts)
        if artifacts
        else "- (none in artifactDirectoryPath; inspect repository docs/plans and transcript.jsonl)"
    )
    skills = load_skill_bodies(skills_root)
    skill_sections = "\n\n".join(
        f"---\n### Active Skill Directive: `{name}`\n\n{body}" for name, body in skills
    )

    return (
        f"[POST-COMPACTION SCOPE & INTEGRITY GUARD — CHECKPOINT step {checkpoint_step}]\n\n"
        "Context compaction just occurred before this turn. Compaction summaries compress prior work "
        "and often label Steps 1..K 'done' even when coupled consumers were skipped, simplified, or left "
        "on retired assumptions.\n\n"
        "MANDATORY POST-COMPACTION PROTOCOL (EXECUTE BEFORE FINAL GATES OR COMPLETION CLAIMS):\n"
        "1. Do NOT rush to the final checklist step or treat prior summary items as settled ground.\n"
        "2. Re-read the user's accepted plan/spec and active artifacts first:\n"
        f"{artifact_lines}\n"
        "3. Audit untouched coupled layers across the whole feature (UI + 404/print/noscript recovery, "
        "forms/hydration, backend/Workers/redirects/CORS origins, telemetry + scheduled reports, "
        "metadata/JSON-LD/translations, privacy/legal disclosures, authority docs, and CI/deploy workflows).\n"
        "4. If you notice even one stale reference or local plumbing mismatch, treat it as a canary for "
        "broader drift—reopen the affected scope and fix the underlying foundation rather than spot-patching "
        "two lines or quietly shrinking the requirement.\n\n"
        f"{skill_sections}"
    )


def handle_payload(payload: dict, skills_root: Path = SKILLS_ROOT) -> dict:
    transcript_raw = payload.get("transcriptPath")
    if not transcript_raw or not isinstance(transcript_raw, str):
        return {}
    transcript_path = Path(transcript_raw)
    if not transcript_path.is_file():
        return {}

    conversation_id = str(payload.get("conversationId") or "default")
    artifact_dir = payload.get("artifactDirectoryPath")
    if not isinstance(artifact_dir, str) or not artifact_dir:
        artifact_dir = None

    state_path = resolve_state_path(conversation_id, artifact_dir)
    prev_state = read_state(state_path)
    last_handled = prev_state.get("lastHandledCheckpointStep")
    if not isinstance(last_handled, int):
        last_handled = None

    latest_cp, planner_after_cp, next_state = scan_transcript(transcript_path, prev_state)
    if latest_cp is None:
        write_state_atomic(state_path, next_state)
        return {}

    # Fire strictly once per fresh CHECKPOINT that has not yet had any post-compaction model response.
    should_fire = (not planner_after_cp) and (last_handled != latest_cp)
    if should_fire:
        next_state["lastHandledCheckpointStep"] = latest_cp
        write_state_atomic(state_path, next_state)
        message = build_injection_message(latest_cp, artifact_dir, skills_root=skills_root)
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": message,
                    }
                }
            ],
            "terminationBehavior": "",
        }

    write_state_atomic(state_path, next_state)
    return {}


def main() -> int:
    try:
        raw_stdin = sys.stdin.read()
        payload = json.loads(raw_stdin) if raw_stdin.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
        result = handle_payload(payload)
    except Exception:
        result = {}
    sys.stdout.write(json.dumps(result))
    sys.stdout.write("\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
