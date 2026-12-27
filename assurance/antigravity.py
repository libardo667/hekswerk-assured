"""Google Antigravity CLI native hooks, not Agent Plugins portable hooks."""
import os
from pathlib import Path
import re

from . import attribution, scope
from .events import Event, Guidance, InvalidEvidence, Notice, command_directory, launch_command

ROLE = "hekswerk_reviewer"
AGENT = f"agents/{ROLE}.md"
HOOKS = "hooks.json"
CLIENT = "Antigravity CLI"
EXECUTABLE = "agy"
TRUST = ("Restart agy, inspect /hooks and check the personal reviewer file. "
         "Subagent-only roles may be hidden in agy agents. Global configuration "
         "is shared with the App. Check workspace overrides "
         "and honor all trust and permission prompts.")
DISPATCH = ("Use invoke_subagent with a new personal hekswerk_reviewer and Workspace inherit. "
            "Skip shadowed roles. Include relevant relative file paths for read_file. "
            "Require each reviewer to start its final send_message with the round tag followed by the word final. Wait for all final findings before editing.")


def home() -> Path:
    return Path(os.environ.get("ASSURANCE_ANTIGRAVITY_HOME") or Path.home() / ".gemini/config").expanduser()


def declares(path: Path) -> bool:
    """Whether a Markdown agent's frontmatter claims the reviewer role."""
    with path.open(encoding="utf-8-sig") as stream:
        if stream.readline().strip() != "---":
            return False
        for line in stream:
            if line.strip() in {"---", "..."}:
                return False
            if re.match(r"""^\s*["']?name["']?\s*:\s*["']?hekswerk_reviewer["']?\s*(#.*)?$""", line, re.I):
                return True
    return False


def check_collision(directory: Path) -> None:
    """Conservative preflight of the two documented custom-agent layouts."""
    agents = directory / "agents"
    if agents.is_symlink():
        raise ValueError(f"refusing symlink {agents}")
    for path in [*agents.glob("*.md"), *agents.glob("*/agent.md")]:
        if path == directory / AGENT:
            continue
        if path.is_file() and declares(path):
            raise ValueError(f"conflicting agent role at {path}")


def agent(brief: str) -> str:
    return """---
name: hekswerk_reviewer
description: Cold engineering review only when requested by a hekswerk-assured continuation.
subagent: true
mainAgent: false
excludeDefaultComponents: true
tools:
  - read_file
  - send_message
---
""" + brief + "\nSend findings to the parent. Start your final send_message with the requested round tag followed by the word final. Ask the parent to run any commands.\n"


def registration(command: str) -> dict:
    handler = {"type": "command", "command": command, "timeout": 30}
    return {"hekswerk-assured": {
        "PreInvocation": [handler],
        "PreToolUse": [{"matcher": "run_command|write_to_file|replace_file_content|multi_replace_file_content|write_file|edit_file", "hooks": [handler]}],
        "PostToolUse": [{"matcher": "run_command|invoke_subagent|send_message", "hooks": [handler]}],
        "Stop": [handler],
    }}


def response(reason: str | Guidance | None) -> dict:
    if isinstance(reason, Guidance):
        return {"injectSteps": [{"systemMessage": {"systemMessage": reason.text}}],
                "terminationBehavior": ""}
    if isinstance(reason, Notice):
        return {}  # No documented way to show a line at Stop. Status and the next turn carry it.
    return {"decision": "continue", "reason": reason} if reason else {}


def outside_cli(raw):
    # The personal config is shared with the App and IDE. Recognize their
    # documented data directories without opening the transcript.
    transcript = raw.get("transcriptPath", "")
    if not isinstance(transcript, str):
        raise ValueError("invalid transcript path")
    return re.search(r"\.gemini/antigravity(?:-ide)?/", transcript.replace("\\", "/"), re.I) is not None


def normalize(raw: dict) -> Event | None:
    if not isinstance(raw, dict):
        raise ValueError("invalid Antigravity event")
    if outside_cli(raw):
        return None
    name = raw.get("hookEventName")
    if name not in ("PreInvocation", "PreToolUse", "PostToolUse", "Stop"):
        raise ValueError("unexpected Antigravity hook event")
    session = raw.get("conversationId")
    root = raw.get("rootConversationId")
    if not all(isinstance(s, str) and s.strip() and "\0" not in s for s in (session, root)):
        raise ValueError("missing conversation identity")
    cwd = raw.get("cwd")
    if cwd == "":
        return None
    if session != root:
        # A child cannot start, continue or cancel a review. Its tool calls count
        # as this turn's work. Otherwise only observe a tagged delivery to this
        # parent. The core also checks the round ID.
        call = raw.get("toolCall")
        if (name == "PreToolUse" and isinstance(call, dict)
                and isinstance(cwd, str) and "\0" not in cwd and Path(cwd).is_absolute()):
            return scoped(raw, root, cwd, child=True)
        if (name == "PostToolUse" and isinstance(call, dict) and call.get("name") == "send_message"
                and isinstance(call.get("args"), dict) and call["args"].get("Recipient") == root):
            message = call["args"].get("Message")
            if isinstance(message, str) and re.match(r"assured-review-[0-9a-f]{16}\s+final\b", message.strip()):
                result = raw.get("result")
                failed = bool(raw.get("error")) or not isinstance(result, str) or not result.strip()
                return Event("delivery", root, cwd, output=message, failed=failed,
                             sender=session, signal="child_message")
        return None
    if not isinstance(cwd, str) or "\0" in cwd or not Path(cwd).is_absolute():
        raise ValueError("invalid cwd")
    if any(raw.get(k) for k in ("cancelled", "canceled", "interrupted", "aborted")):
        return Event("cancel", session, cwd)
    if name == "PreToolUse":
        return scoped(raw, session, cwd)
    if name == "PreInvocation":
        number = raw.get("invocationNum")
        prompt = raw.get("lastUserInput", "")
        if type(number) is not int or number < 0 or not isinstance(prompt, str):
            raise ValueError("invalid invocation")
        if number != 0:
            return None
        return Event("start", session, cwd, invocation=number, prompt=prompt)
    if name == "Stop":
        reason = raw.get("terminationReason")
        if reason == "NO_TOOL_CALL" and raw.get("fullyIdle") is False and not raw.get("error"):
            return Event("busy", session, cwd)
        if reason != "NO_TOOL_CALL" or raw.get("fullyIdle") is not True or raw.get("error"):
            known = {"USER_CANCELED", "MAX_INVOCATIONS", "MAX_FORCED_INVOCATIONS",
                     "MAX_TOKEN_BUDGET_EXCEEDED", "ERROR", "TERMINAL_STEP_TYPE",
                     "TERMINAL_CUSTOM_HOOK", "INJECTED_RESPONSE"}
            return Event("cancel", session, cwd, signal=reason if reason in known else "invalid_stop")
        number = raw.get("executionNum")
        active = raw.get("continuationActive", False)
        if type(number) is not int or number < 0 or type(active) is not bool:
            raise ValueError("invalid execution attempt")
        return Event("stop", session, cwd, continued=active or number > 0)
    try:
        return tool_event(raw, session, cwd)
    except ValueError as error:
        raise InvalidEvidence(Event("command", session, cwd), error) from error


def scoped(raw, session, cwd, child=False):
    call = raw.get("toolCall") or {}
    tool, params = call.get("name"), call.get("args")
    cmd = launch_command(tool, params)
    return Event("scope", session, cwd, targets=scope.targets(tool, params),
                 inspection=scope.inspection(tool, params),
                 edits=attribution.intents(tool, params), command=cmd, child=child,
                 tool_cwd=command_directory(raw, params) if cmd else "")


def tool_event(raw, session, cwd):
    call = raw.get("toolCall")
    output = raw.get("result", "")
    if not isinstance(call, dict) or not isinstance(call.get("args"), dict) or not isinstance(output, str):
        raise ValueError("invalid tool event")
    args = call["args"]
    failed = bool(raw.get("error"))
    if call.get("name") == "run_command":
        command = args.get("CommandLine")
        if not isinstance(command, str) or not command:
            raise ValueError("invalid run_command")
        # A shell command can fail even when the host tool call succeeded.
        status = re.match(r"\s*Command exited with code (-?\d+)\b", output)
        running = re.match(r"\s*(?:Command|Process) (?:is )?(?:still )?running\b", output, re.I)
        failed |= bool(running or (status and int(status[1]) != 0)) or args.get("IsDaemon") is True
        return Event("command", session, cwd, command=command, output=output, failed=failed,
                     tool_cwd=command_directory(raw, args))
    if call.get("name") == "invoke_subagent":
        # CLI 1.6.1 also emits a single {TypeName, Role, Prompt, Workspace}.
        specs = [args] if "TypeName" in args else args.get("Subagents")
        if not isinstance(specs, list):
            raise ValueError("invalid invoke_subagent")
        count = sum(isinstance(s, dict) and s.get("TypeName") == ROLE for s in specs)
        if count:
            return Event("reviewer", session, cwd, signal="dispatch", count=count,
                         output=output, failed=failed)
    return None
