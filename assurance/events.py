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
    turn: str = ""  # Codex only
    prompt: str = ""  # start
    continued: bool = False  # stop
    invocation: int | None = None  # Antigravity PreInvocation
    command: str = ""   # Bash/run_command
    output: str = ""    # command or reviewer result
    failed: bool = False
    count: int = 1
    sender: str = ""
    signal: str = ""  # child_result, dispatch, child_message or termination reason


class InvalidEvidence(ValueError):
    """Malformed tool data with an identifiable parent session."""

    def __init__(self, event, error):
        super().__init__(str(error))
        self.event = event
