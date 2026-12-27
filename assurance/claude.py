"""Claude Code command hooks. See docs/claude.md for observed event semantics."""
import os
from pathlib import Path
import re

from .antigravity import declares
from . import attribution, scope
from .events import Event, Guidance, InvalidEvidence, Notice, command_directory, launch_command

ROLE = "hekswerk_reviewer"
AGENT = f"agents/{ROLE}.md"
HOOKS = "settings.json"  # shared with every other personal setting
CLIENT = "Claude Code"
EXECUTABLE = "claude"
SHELLS = ("Bash", "PowerShell")  # Windows uses PowerShell first when both exist
EVENTS = ("UserPromptSubmit", "Stop", "StopFailure", "SubagentStop", "PreToolUse", "PostToolUse", "PostToolUseFailure")
TRUST = ("Start a new Claude Code session, inspect /hooks for all seven assurance commands "
         "and check that /agents lists hekswerk_reviewer. For automatic delegation, give the "
         "reviewer standing permission in CLAUDE.md. See the Claude Code activation guide.")
# How a finished background agent arrives. A message from another conversation has no hand-back line.
FINISHED = re.compile(r'<task-notification>|<agent-message from="[^"\n]*">\s*\[Subagent hand-back\]')
DISPATCH = ("Use the Agent tool with subagent_type hekswerk_reviewer and run_in_background false. Never fork. "
            "If that role is unavailable, use a fresh general-purpose agent with the personal brief in "
            "$CLAUDE_CONFIG_DIR/agents/hekswerk_reviewer.md (~/.claude by default). "
            "Wait for all tagged final answers before editing any file.")


def home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()


def check_collision(directory: Path) -> None:
    """The frontmatter name identifies a role, in any file or subfolder."""
    agents = directory / "agents"
    if agents.is_symlink():
        raise ValueError(f"refusing symlink {agents}")
    for path in agents.rglob("*.md"):
        if path != directory / AGENT and path.is_file() and declares(path):
            raise ValueError(f"conflicting agent role at {path}")


def agent(brief: str) -> str:
    return """---
name: hekswerk_reviewer
description: Cold engineering review only when requested by a hekswerk-assured continuation.
tools: Read, Grep, Glob, Bash""" + (", PowerShell" if os.name == "nt" else "") + """
---
""" + brief + "\nUse the shell only for commands that leave the workspace unchanged.\n"


def registration(command: str) -> dict:
    if os.name == "nt":
        # Claude Code runs hooks in Git Bash, which drops unquoted backslashes.
        command = command.replace("\\", "/")
    hooks = {}
    for name in EVENTS:
        group = {"hooks": [{"type": "command", "command": command, "timeout": 30}]}
        if name == "PreToolUse":
            group["matcher"] = "^(Bash|PowerShell|Edit|Write|NotebookEdit|MultiEdit)$"
        if name.startswith("PostToolUse"):
            group["matcher"] = "^(Bash|PowerShell)$"
        hooks[name] = [group]
    return {"hooks": hooks}


def _string(raw, key):
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"invalid Claude {key}")
    return value


def normalize(raw: dict) -> Event | None:
    if not isinstance(raw, dict):
        raise ValueError("invalid Claude hook event")
    name = _string(raw, "hook_event_name")
    if name not in EVENTS:
        return None
    if name == "SubagentStop":
        if raw.get("agent_type") != ROLE and not re.search(
                r"(?<![\w-])assured-review-[0-9a-f]{16}(?![\w-])", str(raw.get("last_assistant_message"))):
            return None
    # agent_type alone can describe a main session run with --agent
    elif raw.get("agent_id") and name != "PreToolUse":
        return None
    # A message sent mid-turn repeats the prompt_id. A background completion gets a new one.
    args = dict(session=_string(raw, "session_id"), cwd=_string(raw, "cwd"),
                turn=_string(raw, "prompt_id"), roams=True)
    if name == "PreToolUse":
        tool, params = raw.get("tool_name"), raw.get("tool_input")
        cmd = launch_command(tool, params)
        return Event("scope", **args, targets=scope.targets(tool, params),
                     inspection=scope.inspection(tool, params, raw.get("agent_id") and raw.get("agent_type") == ROLE),
                     edits=attribution.intents(tool, params), command=cmd, child=bool(raw.get("agent_id")),
                     tool_cwd=command_directory(raw, params) if cmd else "")
    if name == "UserPromptSubmit":
        prompt = _string(raw, "prompt")
        return Event("start", **args, prompt=prompt, resumes=bool(FINISHED.match(prompt)))
    if name == "StopFailure":
        return Event("cancel", **args, signal="error")
    if name == "Stop":
        if not isinstance(raw.get("stop_hook_active"), bool):
            raise ValueError("invalid Claude stop_hook_active")
        tasks = raw.get("background_tasks") or []
        if not isinstance(tasks, list):
            raise ValueError("invalid Claude background_tasks")
        # A child can still edit or deliver. Its completion resumes this turn.
        # Shell tasks such as a development server may never finish.
        if any(isinstance(t, dict) and t.get("type") == "subagent" and t.get("status") == "running"
               for t in tasks):
            return Event("busy", **args)
        return Event("stop", **args, continued=raw["stop_hook_active"])
    if name == "SubagentStop":
        output = raw.get("last_assistant_message")
        return Event("reviewer", **args, signal="child_result", output=output if isinstance(output, str) else "",
                     failed=not isinstance(output, str))
    if name == "PostToolUseFailure" and raw.get("is_interrupt") is True:
        return Event("cancel", **args, signal="interrupt")
    try:
        if _string(raw, "tool_name") not in SHELLS:
            return None
        params = raw.get("tool_input")
        if not isinstance(params, dict):
            raise ValueError("invalid Claude tool_input")
        command = _string(params, "command")
        args["tool_cwd"] = command_directory(raw, params)
        if name == "PostToolUseFailure":
            return Event("command", **args, command=command, output=str(raw.get("error") or ""), failed=True)
        result = raw.get("tool_response")
        if not isinstance(result, dict) or not isinstance(result.get("stdout"), str):
            raise ValueError("invalid Claude tool_response")
    except ValueError as error:
        raise InvalidEvidence(Event("command", **args), error) from error
    # Nonzero exits arrive as PostToolUseFailure. Silence here is a success.
    failed = bool(result.get("interrupted") or result.get("backgroundTaskId") or params.get("run_in_background"))
    return Event("command", **args, command=command, output=result["stdout"], failed=failed)


def response(reason: str | Guidance | None) -> dict:
    if isinstance(reason, Guidance):
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                       "additionalContext": reason.text}}
    if isinstance(reason, Notice):
        return {"systemMessage": reason.text}
    return {"decision": "block", "reason": reason} if reason else {}
