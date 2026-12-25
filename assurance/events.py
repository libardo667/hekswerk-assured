"""Small boundary shared by native adapters. Raw text lives only for the current call."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Guidance:
    """Once per new baseline, never a request to resume the agent."""
    text: str


@dataclass(frozen=True)
class Event:
    kind: str  # start, stop, busy, cancel, reviewer, delivery, command
    session: str
    cwd: str
    turn: str = ""  # Codex and Claude
    prompt: str = ""  # start
    continued: bool = False  # stop
    invocation: int | None = None  # Antigravity PreInvocation
    targets: tuple[str, ...] = ()  # literal path hints from PreToolUse
    command: str = ""   # Bash/run_command
    output: str = ""    # command or reviewer result
    failed: bool = False
    count: int = 1
    sender: str = ""
    signal: str = ""  # child_result, dispatch, child_message or termination reason
    tool_cwd: str = ""  # command location override, separate from session routing
    roams: bool = False  # cwd follows the shell. Keep the workspace where the turn started


def command_directory(raw, params):
    """Use the tool's working directory when reported, else the event cwd."""
    for source, keys in ((raw, ("tool_cwd",)), (params, ("Cwd", "cwd", "workdir", "work_dir"))):
        for key in keys:
            value = source.get(key)
            if value is None or value == "":
                continue
            if not isinstance(value, str) or "\0" in value:
                raise ValueError("invalid command directory")
            return value
    return ""


class InvalidEvidence(ValueError):
    """Malformed tool data with an identifiable parent session."""

    def __init__(self, event, error):
        super().__init__(str(error))
        self.event = event
