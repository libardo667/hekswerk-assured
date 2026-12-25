"""Small, snapshot-bound evidence exports for the experiment designer.

Callers and keywords are lexical hints, not a call graph. Neither comment
masking nor the credential heuristics are a general data-loss boundary.
"""
import ast
import io
import os
from pathlib import Path
import re
import shutil
import stat
import time
import tokenize

from . import workspace
from .storage import digest


FILE_BYTES = 32 * 1024
INITIAL_BYTES = 40 * 1024
TOTAL_BYTES = 96 * 1024
MAX_SCAN = 512
MAX_CHANGED = 64
MAX_FILES = 32
MAX_MORE = 8

SENSITIVE = re.compile(
    r"(?i)(?:^|[_.-])(?:credentials?|secrets?|tokens?|passwords?|passwd|netrc|"
    r"authinfo|private[-_]?key|id_rsa|id_ed25519|env|keystore|tfstate|pem|pfx|p12|key)(?:$|[_.-])"
)
CREDENTIAL = re.compile(
    r"(?i)-----BEGIN [^-\r\n]*PRIVATE KEY-----|"
    r"\b(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-)[\w-]{12,}|\b(?:AKIA|ASIA)[A-Z0-9]{16}|"
    r"\bbasic[ \t]+[A-Za-z0-9+/]{6,}={0,2}\b|"
    r"\bbearer[ \t]+[\w.+/-]{8,}|\b\w{1,32}://[^/\s:]+:[^/\s@]+@|"
    r"""(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)["']?\s*[:=]\s*["'][^"'\n]+["']|"""
    r"(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)[\"']?\s*[:=]\s*[\"']?[^\s'\"{},;]{4,}"
)
DEFINITION = re.compile(
    r"\b(?:(?:def|class|function|fn|func|const|let|var)\s+|exports\.)([A-Za-z_]\w*)"
)
IMPORT = re.compile(r"\b(?:from|import|require|include|use|mod)\b")
DOCS = {".md", ".rst", ".adoc", ".txt", ".json", ".yaml", ".yml"}
CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
WORD = re.compile(r"[a-z0-9]{3,}")
COMMON = set("the and that this with for from into you when what then should not have has add make use".split())


def safe_name(name):
    if (not isinstance(name, str) or not name or len(name) > 512 or not name.isprintable()
            or "\\" in name or ":" in name):
        return False
    return all(part and not part.startswith(".") and not part.endswith((".", " "))
               and not SENSITIVE.search(part) for part in name.split("/"))


def read_regular(root, name):
    """Walk relative to directory handles where available, including every parent."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"):
        directory = flags | os.O_DIRECTORY
        parent = os.open(root, directory)
        try:
            for part in name.split("/")[:-1]:
                child = os.open(part, directory, dir_fd=parent)
                os.close(parent)
                parent = child
            leaf = name.split("/")[-1]
            info = os.stat(leaf, dir_fd=parent, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("not a file")
            fd = os.open(leaf, flags, dir_fd=parent)
        finally:
            os.close(parent)
    else:
        path = workspace.safe(root, name)
        info = path.lstat()
        if path.resolve(strict=True) != path or not stat.S_ISREG(info.st_mode):
            raise ValueError("not a file")
        fd = os.open(path, flags | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as stream:
        if (info.st_nlink != 1 or info.st_size > FILE_BYTES
                or not os.path.samestat(info, os.fstat(stream.fileno()))):
            raise ValueError("unavailable")
        data = stream.read(FILE_BYTES + 1)
        if len(data) != info.st_size:
            raise ValueError("changed size")
    return data, info.st_mode


# Only mask unambiguous single/double quoted literals and comments. An
# unmatched quote, regexp/division slash, template or line splice falls back
# to raw text. Do not treat string contents like URLs as comments.
C_TOKENS = re.compile(
    r"""//[^\r\n]*|/\*[\s\S]*?\*/|"(?:[^"\\\r\n]|\\.)*"|'(?:[^'\\\r\n]|\\.)*'|[/`"']"""
)


def mask(name, text):
    ext = Path(name).suffix.lower()
    if ext in (".py", ".pyi") and "#" in text:
        lines = text.split("\n")
        try:
            for token in tokenize.generate_tokens(io.StringIO(text).readline):
                if token.type == tokenize.ERRORTOKEN:
                    return text
                if token.type == tokenize.COMMENT:
                    row, col = token.start
                    lines[row - 1] = lines[row - 1][:col] + lines[row - 1][token.end[1]:]
        except (tokenize.TokenError, SyntaxError):
            return text
        return "\n".join(lines)
    if ext in (".js", ".cjs", ".mjs", ".ts", ".c", ".h", ".java"):
        if "\\\n" in text or "\\\r" in text:
            return text
        result, offset = [], 0
        for match in C_TOKENS.finditer(text):
            value = match[0]
            if len(value) == 1:
                return text
            if value.startswith("/"):
                result.extend((text[offset:match.start()], " " + "\n" * value.count("\n")))
                offset = match.end()
        return "".join(result) + text[offset:]
    return text


def words(text):
    return set(WORD.findall(text.lower())) - COMMON


class Selection:
    """One review. Initial excerpts hide comments where safe. Explicit requests
    opt into original text. The sandbox always receives the original bytes.
    """

    def __init__(self, root, snapshot, changed, request, *, executable=None):
        self.root = Path(root).resolve(strict=True)
        if self.root in (Path.home().resolve(), self.root.parent):
            raise ValueError("unsafe review root")
        self.files = snapshot["files"]
        # Snapshot hashes also include the Git index. Reconstruct that component
        # rather than trusting later reads of an already authorized filename.
        self.index = {}
        if workspace.has_git(self.root):
            self.index, _ = workspace.inventory(
                self.root, executable or shutil.which("git"), time.monotonic() + 10)
        self.changed = list(dict.fromkeys(changed))
        self.terms = words(request[:8192])
        self.log = []
        self._raw = {}
        self._used = 0

    def _read(self, name):
        if not safe_name(name) or name not in self.files:
            return None
        try:
            raw, mode = read_regular(self.root, name)
            expected = digest(self.index.get(name, "") + "|" + str(mode & 0o111) + digest(raw))
            if expected != self.files[name] or re.search(rb"[\x00-\x08\x0b\x0e-\x1f\x7f]", raw):
                return None
            text = raw.decode("utf-8")
            if not CREDENTIAL.search(text):
                return text
        except (ValueError, OSError, RuntimeError):
            pass
        return None

    def _offer(self, entries, result, name, category, text):
        info = {"category": category, "path": digest(name) if isinstance(name, str) else None}
        entries.append(info)
        if text is None:
            info["denied"] = "unsafe, missing, oversized or changed"
            return
        raw = text.encode("utf-8")
        size = len(name.encode("utf-8")) + len(raw)
        limit = TOTAL_BYTES if category == "requested" else INITIAL_BYTES
        if self._used + size > limit or (name not in self._raw and len(self._raw) >= MAX_FILES):
            info["denied"] = "budget"
            return
        view = text if category == "requested" else mask(name, text)
        self._used += size
        result[name] = view
        self._raw[name] = raw
        info.update(view="raw" if view == text else "masked", sha256=digest(raw), shown=digest(view))

    def initial(self):
        if self.log:
            raise ValueError("initial selection already made")
        result, entries = {}, []
        record = {"phase": "initial", "entries": entries, "changed": len(self.changed)}
        self.log.append(record)
        symbols, modules = set(), set()
        for name in self.changed[:MAX_CHANGED]:
            text = self._read(name)
            self._offer(entries, result, name, "changed", text)
            if text is not None:
                symbols.update(DEFINITION.findall(mask(name, text)))
            if safe_name(name) and len(Path(name).stem) >= 3:
                modules.add(Path(name).stem)

        candidates = set(self.files).difference(self.changed)
        ordered = sorted(candidates, key=lambda n: (-len(words(n) & self.terms), n))
        ranked = []
        record["scanned"] = 0
        deadline = time.monotonic() + 3
        scanned_bytes = 0
        for name in ordered[:MAX_SCAN]:
            if (self._used >= INITIAL_BYTES or len(self._raw) >= MAX_FILES
                    or scanned_bytes >= 8 * 1024**2 or time.monotonic() >= deadline):
                break
            record["scanned"] += 1
            text = self._read(name)
            if not text:
                continue
            scanned_bytes += len(text.encode("utf-8"))
            code = mask(name, text)
            calls = imports = 0
            if Path(name).suffix.lower() not in DOCS:
                calls = len(symbols.intersection(CALL.findall(code)))
                imports = sum(1 for line in code.splitlines() if IMPORT.search(line)
                              and modules.intersection(re.findall(r"\w+", line)))
            score = len((words(name) | words(code)) & self.terms)
            if calls or imports or score:
                ranked.append((-(calls + imports), -score, name, text))

        record["unscanned"] = len(candidates) - record["scanned"]
        for caller, _, name, text in sorted(ranked):
            if self._used >= INITIAL_BYTES or len(self._raw) >= MAX_FILES:
                break
            self._offer(entries, result, name, "caller" if caller else "keyword", text)
        return result

    def more(self, paths, reason):
        result, entries = {}, []
        record = {"phase": "more", "entries": entries,
                  "reason": digest(reason) if isinstance(reason, str) else None}
        self.log.append(record)
        if (not isinstance(paths, list) or not 1 <= len(paths) <= MAX_MORE
                or not isinstance(reason, str) or not reason.strip() or len(reason) > 512):
            record["denied"] = "invalid request"
            return {}
        for name in paths:
            self._offer(entries, result, name, "requested", self._read(name))
        return result

    def missing(self):
        """Conservative guard against running with an accidental fallback import."""
        omitted = self.files.keys() - self._raw.keys()
        needed = {name for name in self.changed if name.endswith(".py") and name in omitted}
        def dependency(parts):
            for end in range(1, len(parts)+1):
                prefix = "/".join(parts[:end])
                for candidate in (prefix + ".py", prefix + "/__init__.py"):
                    if candidate in omitted:
                        needed.add(candidate)

        for name, raw in self._raw.items():
            if not name.endswith(".py"):
                continue
            package = name.split("/")[:-1]
            dependency(package)
            try:
                tree = ast.parse(raw.decode())
            except (SyntaxError, ValueError, RecursionError):
                raise ValueError("cannot inspect local imports") from None
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        dependency(alias.name.split("."))
                elif isinstance(node, ast.ImportFrom):
                    base = package[:len(package)-node.level+1] if node.level else []
                    if node.module:
                        base += node.module.split(".")
                    for alias in node.names:
                        dependency(base + [alias.name])
        return len(needed)

    def export(self):
        return self._raw.copy()
