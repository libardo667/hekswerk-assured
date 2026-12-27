"""Codex command hooks. See docs/codex.md for trust and event semantics."""
import json
import os
from pathlib import Path
import re
import tomllib

from . import attribution, scope
from .events import Event, Guidance, InvalidEvidence, Notice, command_directory, launch_command

ROLE = "hekswerk_reviewer"
AGENT = f"agents/{ROLE}.toml"
HOOKS = "hooks.json"
CLIENT = "Codex CLI"
EXECUTABLE = "codex"
TRUST = ("Open /hooks in a new local Codex session. Inspect and trust all six "
         "assurance commands, including Interrupt. Keep hooks and subagents enabled.")
DISPATCH = ("Spawn hekswerk_reviewer fresh (fork_turns=none if offered). If shadowed or no role "
            "selector, use a fresh generic subagent with the personal brief in "
            "$CODEX_HOME/agents/hekswerk_reviewer.toml (~/.codex by default). Disclose inherited history. "
            "Wait for all tagged final answers before editing any file.")


def home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()


def check_collision(directory: Path) -> None:
    """Codex uses a role's declared name, even in a differently named file."""
    config = directory / "config.toml"
    for path in (config, *(directory / "agents").glob("*.toml")):
        if path == directory / AGENT or not path.is_file():
            continue
        try:
            with path.open("rb") as stream:
                data = tomllib.load(stream)
        except (ValueError, RecursionError):
            raise ValueError(f"cannot check Codex agent names in {path}") from None
        agents = data.get("agents")
        if path == config:
            collision = isinstance(agents, dict) and ROLE in agents
        else:
            collision = data.get("name") == ROLE
        if collision:
            raise ValueError(f"existing Codex agent {ROLE} in {path}")


def agent(brief: str) -> str:
    return (f'name = "{ROLE}"\n'
            'description = "Independent cold review of changed engineering behavior."\n'
            f'developer_instructions = {json.dumps(brief, ensure_ascii=False)}\n'
            '[features]\nmemories = false\napps = false\nrequest_permissions_tool = false\n')


def registration(command: str) -> dict:
    hooks = {}
    for name in ("UserPromptSubmit", "Stop", "Interrupt", "SubagentStop", "PreToolUse", "PostToolUse"):
        group = {"hooks": [{"type": "command", "command": command,
                            "timeout": 3 if name == "Interrupt" else 30}]}
        if name == "PreToolUse":
            group["matcher"] = "^(Bash|apply_patch|Edit|Write)$"
        if name == "PostToolUse":
            group["matcher"] = "^Bash$"
        hooks[name] = [group]
    return {"hooks": hooks}


def _string(raw, key):
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"invalid Codex {key}")
    return value


def normalize(raw: dict) -> Event | None:
    if not isinstance(raw, dict):
        raise ValueError("invalid Codex hook event")
    name = _string(raw, "hook_event_name")
    if name == "SubagentStop":
        if _string(raw, "agent_type") != ROLE and not re.search(
                r"(?<![\w-])assured-review-[0-9a-f]{16}(?![\w-])", str(raw.get("last_assistant_message"))):
            return None
    elif (raw.get("agent_id") or raw.get("agent_type")) and name != "PreToolUse":
        return None
    if name not in {"UserPromptSubmit", "Stop", "Interrupt", "PreToolUse", "PostToolUse", "SubagentStop"}:
        return None
    args = dict(session=_string(raw, "session_id"), cwd=_string(raw, "cwd"),
                turn=_string(raw, "turn_id"))
    if name == "Interrupt" or any(raw.get(k) for k in (
            "aborted", "cancelled", "canceled", "interrupted", "is_cancelled", "is_aborted")):
        return Event("cancel", **args)
    if name == "PreToolUse":
        hints = scope.targets(raw.get("tool_name"), raw.get("tool_input"))
        tool_dir = raw.get("tool_cwd")
        if isinstance(tool_dir, str) and tool_dir:
            base = Path.home().resolve()
            directory = scope.locate(base, args["cwd"], tool_dir)
            hints = (str(directory), *(str(scope.locate(base, directory, hint)) for hint in hints))
        cmd = launch_command(raw.get("tool_name"), raw.get("tool_input"))
        if cmd:
            tool_dir = command_directory(raw, raw["tool_input"])
        return Event("scope", **args, targets=hints, command=cmd, tool_cwd=tool_dir if isinstance(tool_dir, str) else "",
                     inspection=scope.inspection(raw.get("tool_name"), raw.get("tool_input"),
                                                 raw.get("agent_type") == ROLE),
                     child=bool(raw.get("agent_id") or raw.get("agent_type")),
                     edits=attribution.intents(raw.get("tool_name"), raw.get("tool_input")))
    if name == "UserPromptSubmit":
        return Event("start", **args, prompt=_string(raw, "prompt"))
    if name == "Stop":
        if raw.get("error") or raw.get("stop_reason") in {
                "interrupt", "interrupted", "cancelled", "canceled", "aborted", "error"}:
            return Event("cancel", **args)
        if not isinstance(raw.get("stop_hook_active"), bool):
            raise ValueError("invalid Codex stop_hook_active")
        return Event("stop", **args, continued=raw["stop_hook_active"])
    if name == "SubagentStop":
        output = raw.get("last_assistant_message")
        return Event("reviewer", **args, signal="child_result", output=output if isinstance(output, str) else "",
                     failed=bool(raw.get("error")) or not isinstance(output, str))
    try:
        if _string(raw, "tool_name") != "Bash":
            return None
        params = raw.get("tool_input")
        if not isinstance(params, dict):
            raise ValueError("invalid Codex tool_input")
        command = _string(params, "command")
        args["tool_cwd"] = command_directory(raw, params)
    except ValueError as error:
        raise InvalidEvidence(Event("command", **args), error) from error
    output = raw.get("tool_response")
    failed = bool(raw.get("error") or raw.get("is_error"))
    if isinstance(output, dict):
        failed |= bool(output.get("error") or output.get("is_error") or output.get("exit_code", 0))
        output = output.get("output", output.get("stdout", ""))
    if not isinstance(output, str):
        output = ""
    if re.search(r"(?im)^(?:Process exited with code|Exit code:)\s+(?!0\b)\S+|^Process running with session ID", output):
        failed = True
    return Event("command", **args, command=command, output=output, failed=failed or not output)


def response(reason: str | Guidance | None) -> dict:
    if isinstance(reason, Guidance):
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                       "additionalContext": reason.text}}
    if isinstance(reason, Notice):
        return {"systemMessage": reason.text}
    return {"decision": "block", "reason": reason} if reason else {}
