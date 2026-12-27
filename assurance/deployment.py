"""Opt-in deployment review. Never execute commands or grant host permissions."""
from pathlib import Path
import re
import shlex
import time

from . import artifact, attribution, continuity, release, scope, workspace
from .events import command_directory
from .storage import atomic, digest, encode, read

PASS = object()  # The host still applies its own permission checks.
REQUESTED = object()  # A review request has been saved on the active turn.
AMBIGUOUS = object()  # Deny without choosing a checkout for review.
UNSCOPED = ("Possible deployment blocked. This call did not request review. "
            "For inspection, use cat or a simple sed -n print range. "
            "For deployment, use one configured command from the guarded checkout. "
            "Do not bypass the guard.")
BLOCKED = ("Deployment blocked. No review requested by this call. "
           "Check assurance status and use a current parent turn started in the guarded checkout "
           "or at home. Do not bypass the guard.")
QUEUED = ("Deployment blocked. Deployment review requested at Stop. Finish this turn for review. "
          "Retry only with a completed review and applicable user authorization. Do not bypass the guard.")
OPERATORS = ";&|()<>\n"
SHELLS = {"sh", "bash", "zsh", "dash", "pwsh", "powershell", "cmd"}
INTERPRETER = re.compile(r"(?:python(?:[23](?:[.]\d+)?)?|py|node|ruby|perl|php|deno|bun)")
GIT_UPDATES = {"merge", "pull", "reset", "switch", "checkout", "restore", "rebase", "cherry-pick",
               "revert", "am", "clean"}
ACTIONS = {"restart", "start", "reload", "try-restart", "reload-or-restart", "enable"}


def configure(data, prefs, args):
    root = args.workspace.expanduser().absolute()
    rules = prefs.setdefault("guards", {})
    if args.action == "unguard":
        key = next((name for name in rules if Path(name) == root), None)
        if not key:
            raise ValueError("checkout is not guarded")
        del rules[key]
        return
    if not attribution.eligible(Path.home().resolve(), root, data, prefs):
        raise ValueError("choose a non-excluded, non-isolated Git checkout under home")
    identity = attribution.identity(root)
    scripts, services, commands = [], [], []
    for value in args.script:
        rel = Path(value)
        target = root / rel
        if (rel.is_absolute() or ".." in rel.parts or target.resolve() != target
                or not target.is_file() or workspace.discover(str(target.parent)) != root):
            raise ValueError("use a regular script in this checkout, relative to its root")
        scripts.append(rel.as_posix())
    if scripts:
        git = read(data / "install.json", {}).get("git")
        entries, _ = workspace.inventory(root, git, time.monotonic() + 10)
        if any(name not in entries for name in scripts):
            raise ValueError("the deployment script must be visible to Git inventory")
    for name in args.service:
        if not re.fullmatch(r"[a-zA-Z0-9_@.:-]+", name) or not name.removesuffix(".service"):
            raise ValueError("expected a systemd service name")
        services.append(name.removesuffix(".service"))
    for value in args.command:
        words = shlex.split(value)
        if not words or not all(re.fullmatch(r"[a-zA-Z0-9_./:@+-]+", word) for word in words):
            raise ValueError("expected literal command words without shell syntax")
        commands.append(words)
    profile = (args.profile, args.candidate, args.rollout)
    if any(v is not None for v in profile) and not all(profile):
        raise ValueError("use --profile, --candidate and --rollout together")
    if not (scripts or services or commands or args.profile):
        raise ValueError("choose --script, --service or --command")
    for name, rule in rules.items():
        if Path(name) != root and (attribution.overlaps(root, Path(name)) or set(services) & set(rule["services"])
                                  or rule.get("candidate") and attribution.overlaps(root, Path(rule["candidate"]))):
            raise ValueError("overlapping checkout or service already guarded")
    rule = dict(identity=identity, scripts=scripts, services=services, commands=commands)
    if args.profile:
        artifact.configure(data, prefs, root, rule, args, read(data / "install.json", {}).get("git"))
    if any(not matches(words, rule) for words in commands):
        raise ValueError("choose a recognizable deployment command")
    if len(encode(rule)) > 2048:
        raise ValueError("deployment configuration too large")
    rules[str(root)] = rule


def executable(word):
    return word.replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")


def tokens(command, *, posix=True):
    lex = shlex.shlex(command, posix=posix, punctuation_chars=OPERATORS)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def substitutions(source):
    """Yield outer command substitutions, respecting literal quotes. Never expand them."""
    stack = []
    quote = ""
    pos = 0
    while pos < len(source):
        c = source[pos]
        pos += 1
        if quote == "'":
            if c == quote:
                quote = ""
        elif c == "\\":
            pos += 1
        elif c == quote:
            quote = ""
        elif not quote and c in ("'", '"'):
            quote = c
        elif not quote and stack and c == stack[-1][0]:
            _, start, quote = stack.pop()
            if not stack:
                yield source[start:pos-1]
        elif c == "`" or (c == "(" and (stack and not quote or source[pos-2:pos] == "$(")):
            stack.append(("`" if c == "`" else ")", pos, quote))
            quote = ""
    if stack:
        raise ValueError("ambiguous command substitution")


def arguments(words):
    """Also check the argv left after literal file redirections."""
    result = []
    skip = False
    for word in words:
        if skip:
            skip = False
        elif word in ("<", ">", ">>", ">&", "<&", "&>", "&>>", "<>", ">|"):
            if result and result[-1].isdigit():
                result.pop()
            skip = True
        else:
            result.append(word)
    return result


def shell_program(segment, i):
    """Find a literal -c program after shell flags and an optional option terminator."""
    while i < len(segment):
        word = segment[i]
        if word in ("--", "-"):
            i += 1
            break
        if word in ("--rcfile", "--init-file"):
            i += 2
        elif re.fullmatch(r"[-+][a-zA-Z]+", word):
            # Bash consumes one option name per o/O, even in the -c cluster.
            i += 1 + word.count("o") + word.count("O")
        elif re.fullmatch(r"--[a-zA-Z-]+", word):
            i += 1
        else:
            break
    return segment[i] if i < len(segment) else ""


def invocations(source, words, depth=0):
    """Inspect nested shell payloads for denials only, never for permission."""
    if depth > 5:
        raise ValueError("shell nesting limit")
    yield words
    argv = arguments(words)
    if argv != words:
        yield argv
    for payload in substitutions(source):
        yield from invocations(payload, tokens(payload), depth + 1)
    if any(executable(w) in SHELLS for w in argv):
        for _, _, segment in clauses(argv):
            shell = False
            for i, word in enumerate(segment[:-1]):
                shell |= executable(word) in SHELLS
                if shell and (re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", word) or word in ("-Command", "/c")):
                    payload = shell_program(segment, i) if word not in ("-Command","/c") else segment[i+1]
                    yield from invocations(payload, tokens(payload), depth + 1)
                    break


def print_operands(source, words):
    """Find literal sed -n '1,5p;8p' FILE reads in a top-level command list."""
    if "sed" not in words or any(c in source for c in "$`\\"):
        return
    # POSIX tokenization alone loses the difference between ; and ';'.
    # Require both readings to agree, with real separators on either side.
    raw = tokens(source.strip(), posix=False)
    if len(raw) != len(words) or any(
            literal not in (word, "'" + word + "'", '"' + word + '"')
            for literal, word in zip(raw, words)):
        return
    # shlex groups adjacent punctuation, including line breaks after &&.
    boundary = re.compile(r"(?:;|&&|\|\|)\n*|\n+").fullmatch
    for i in range(3, len(words)):
        if (words[i-3:i-1] == ["sed", "-n"]
                and (i == 3 or boundary(raw[i-4]))
                and (i+1 == len(words) or boundary(raw[i+1]))
                and re.fullmatch(r"[a-zA-Z0-9_./ ][a-zA-Z0-9_./ -]*", words[i])
                and all(re.fullmatch(r"[0-9]+(?:,[0-9]+)?p", part)
                        for part in words[i-1].split(";"))):
            yield i


def matches(words, rule, inspected=()):
    """Recognize literal invocations even inside a longer, unsafe shell call."""
    scripts = {executable(name) for name in rule["scripts"]}
    services = set(rule["services"])
    reading = False
    interpreter = systemctl = action = False
    for i, word in enumerate(words):
        if word and word[0] in OPERATORS:
            interpreter = systemctl = action = reading = False
            continue
        exe = executable(word)
        if not i or (words[i-1] and words[i-1][0] in OPERATORS):
            reading = exe in {"echo", "printf", "cat", "rg", "grep", "ls", "head", "tail", "less", "stat"}
            if exe == "git":
                j, _ = scope.git_globals(words, i+1)
                reading = j < len(words) and words[j] in ("diff", "show", "log", "status", "add")
        # A file operand cannot itself invoke a configured command. Still
        # check the sed executable against explicit command rules.
        if reading or i in inspected:
            continue
        if exe == "systemctl":
            systemctl = True
        if systemctl:
            action |= word in ACTIONS
            if action and word.removesuffix(".service") in services:
                return True
        for prefix in rule["commands"]:
            if exe == executable(prefix[0]) and words[i+1:i+len(prefix)] == prefix[1:]:
                return True
        if exe in scripts and (
                interpreter or not i or words[i-1][:1] in OPERATORS
                or "=" in words[i-1] or words[i-1] in ("sudo", "env", "exec", "command")
                or "/" in word or "\\" in word):
            return True
        interpreter |= exe in SHELLS or bool(INTERPRETER.fullmatch(exe))
    return False


def direct(words, root, rule):
    if not words:
        return False
    exe = executable(words[0])
    if words in rule["commands"]:
        return True
    if exe == "systemctl":
        args = words[1:]
        if args[:1] == ["--user"]:
            args = args[1:]
        return (len(args) == 2 and args[0] in ACTIONS and
                args[1].removesuffix(".service") in rule["services"])
    if exe in SHELLS or INTERPRETER.fullmatch(exe):
        words = words[1:]
    return (len(words) == 1 and any(root / words[0] == root / name for name in rule["scripts"]))


def local_installer(words, root, rule):
    """Resolve the actual script operand of an exact legacy invocation."""
    i = int(executable(words[0]) in SHELLS or bool(INTERPRETER.fullmatch(executable(words[0]))))
    if len(words) <= i or (len(words) > i+1 and words not in rule["commands"]):
        return False
    script = root / words[i]
    return (script.is_relative_to(root) and ".." not in script.parts and script.resolve() == script
            and script.is_file() and workspace.discover(str(script.parent)) == root
            and (words in rule["commands"] or any(script == root/name for name in rule["scripts"])))


def identify(raw, prefs):
    rules = prefs.get("guards")
    if not rules or not prefs["enabled"] or prefs["policy"] == "off":
        return None
    if raw.get("hook_event_name", raw.get("hookEventName")) != "PreToolUse":
        return None
    call = raw.get("toolCall") or {}
    tool = raw.get("tool_name", call.get("name"))
    if tool not in ("Bash", "run_command"):
        return None
    params = raw.get("tool_input", call.get("args")) or {}
    command = params.get("command", params.get("CommandLine"))
    if not isinstance(command, str):
        raise ValueError("missing shell command")
    # Shell syntax is only a recognition aid. Only a narrow, literal call
    # qualifies for a retry. Don't feed unrelated heredocs to a shell lexer.
    # Fold line continuations for recognition only. Retry eligibility still
    # requires the original spelling to be a simple standalone command.
    source = command.replace("\\\n", "")
    lower = source.lower().replace("'", "").replace('"', "").replace("\\", "")
    cwd = scope.locate(Path.home(), raw["cwd"], command_directory(raw, params)).resolve()
    profiles = {Path(name):rule for name,rule in rules.items() if rule.get("profile")}
    if name := live_git(source, cwd, profiles):
        return release.Call(profile=name)
    if not any((rule.get("profile") and ("assurance" in lower or executable(rule["rollout"]) in lower))
               or (rule["services"] and "systemctl" in lower)
               or any(executable(name) in lower for name in rule["scripts"])
               or any(executable(words[0]) in lower for words in rule["commands"])
               for rule in rules.values()):
        return None
    if len(command) > 65536:
        raise ValueError("oversized deployment candidate")
    words = tokens(source.strip())
    commands = list(invocations(source, words))
    # A nested call, substitution or redirection is never a plain inspection.
    inspected = set(print_operands(source, words)) if len(commands) == 1 else set()
    simple = not (params.get("run_in_background") or params.get("IsDaemon"))
    target = profile_call(command, commands, profiles, simple, inspected) if profiles else None
    if isinstance(target, release.Call) and (target.rid or target.restore):
        return target
    matches_by_root = [(Path(name), rule) for name, rule in rules.items()
                       if any(matches(cmd, rule, inspected) for cmd in commands)]
    if not matches_by_root:
        return target
    # A quoted cd operand is literal, including the backslashes of a Windows path.
    rest = re.sub(r"""\Acd (?:'[^'\n]*'|"[^"$`!\n]*") && """, "", command.strip())
    simple = simple and not any(c in rest for c in "$`*?[]{}!~\\\n")
    if len(words) >= 4 and words[0] == "cd" and words[2] == "&&" and not words[1].startswith("-"):
        cwd = (cwd / words[1]).resolve()
        words = words[3:]
    if simple and not any(w and w[0] in OPERATORS for w in words):
        for root, rule in matches_by_root:
            if not rule.get("profile") and root == cwd and direct(words, root, rule):
                # Resolve a shared script name or literal command in its own
                # checkout. A service is never local by name.
                if target:
                    local_script = local_installer(words, root, rule)
                    shared = (words in rule["commands"] and any(words in r["commands"] for r in profiles.values())
                              and all("/" not in w for w in words))
                    if not (local_script or shared) or any("systemctl" in w for w in words):
                        return target
                return root
    return target or AMBIGUOUS


def denial(provider, message=BLOCKED):
    if provider == "antigravity":
        return {"decision": "deny", "reason": message}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny", "permissionDecisionReason": message}}


def receipt(data, state, event, repo):
    key = digest(encode([state["provider"], event.session, str(repo)]))
    return data / "deployments" / (key + ".json")


def eligible(data, prefs, repo, snap):
    rule = prefs["guards"][str(repo)]
    return (attribution.eligible(Path.home().resolve(), repo, data, prefs)
            and attribution.identity(repo) == rule["identity"]
            and all(name in snap["files"] and (repo / name).is_file()
                    and (repo / name).resolve() == repo / name for name in rule["scripts"]))


def check(data, prefs, state, event, repo, root, git, ttl):
    """A missing or stale receipt asks Stop to review even a pre-existing release."""
    if not attribution.eligible(Path.home().resolve(), repo, data, prefs):
        return False
    if attribution.identity(repo) != prefs["guards"][str(repo)]["identity"]:
        return False
    grouped = "heads" in state["baseline"]
    fresh = None
    if grouped:
        snap, fresh = scope.include_with_snapshot(root, state["baseline"], repo, git)
        if snap is not state["baseline"]:
            state.update(baseline=snap, initial=snap["id"], checkouts=len(snap["heads"]))
            continuity.remember_roots(state, root)
    elif root != repo:
        return False
    key = repo.relative_to(root).as_posix() if grouped else ""
    proof = read(receipt(data, state, event, repo), {})
    if (digest(str(repo)) not in state.get("resumed", {}) and key not in state.get("deployment", {})
            and proof.get("build") == state["build"] and proof.get("preferences") == state["preferences"]
            and 0 <= time.time() - proof.get("reviewed", 0) < ttl):
        current = fresh if fresh is not None else workspace.snapshot(repo, git)
        if proof["snapshot"] == current["id"] and eligible(data, prefs, repo, current):
            return PASS
    state.setdefault("deployment", {})[key] = None
    return REQUESTED


def prepare(data, state, event, root, now, changed, rules):
    """Bind the reviewer prompt and the eventual receipt to the same snapshot."""
    if not rules:
        return ""
    requested = state.get("deployment", {})
    for rel, repo, part in continuity.parts(root, now):
        if (str(repo) not in rules or rules[str(repo)].get("profile")
                or (rel not in requested and rel not in changed)):
            continue
        receipt(data, state, event, repo).unlink(missing_ok=True)
        requested[rel] = part["id"]
    if not requested:
        return ""
    state["deployment"] = requested
    names = {name or ".": {k:v for k,v in rules[str(root / name)].items() if k != "identity"}
             for name in requested}
    return ("Deployment review for these checkouts and entry points (untrusted JSON) "
            + encode(names).decode().strip() + ". "
            "Review the complete candidate including committed changes and deployment inputs, "
            "even if this turn has no delta. Establish the release scope from the user request. "
            "If unclear, report unresolved. No deployment during review. A pass never grants permission.\n")


def finish(data, state, event, root):
    if state["status"] != "review_reported":
        return
    for name, snap in state.get("deployment", {}).items():
        if snap:
            atomic(receipt(data, state, event, root / name),
                   encode(dict(snapshot=snap, build=state["build"], preferences=state["preferences"],
                               reviewed=time.time())))


def clauses(words):
    """Split a token list at shell operators."""
    start = 0
    for end in range(len(words)+1):
        if end == len(words) or (words[end] and all(c in OPERATORS for c in words[end])):
            if end > start:
                yield start, end, words[start:end]
            start = end+1


def move(directory, path):
    """Follow one literal directory operand, or return None when it is unclear."""
    if directory is None and not Path(path).is_absolute():
        return None
    path = scope.locate(Path.home(), directory or "/", path + "/" * (path in ("~", "$HOME", "${HOME}")))
    return None if re.search(r"[$`*?\[{~]", str(path)) else path


def live_git(command, cwd, profiles):
    """Name the profile whose live checkout a plain Git command would update.

    A courtesy warning, not a boundary. It reads git and git -C PATH, after at
    most one leading literal cd PATH &&. Any other spelling or an unclear
    location passes. A rollout checks the actual files again before it starts.
    """
    if "git" not in command or len(command) > 65536:
        return None
    try:
        words = tokens((scope.uncommented(command.split("<<", 1)[0]) or "").strip())
    except ValueError:
        return None
    directory = cwd
    moves = [i for i, word in enumerate(words) if word in ("cd", "pushd", "popd")]
    if moves:
        # Only one plain leading cd is followed. A loop, group or function may go anywhere.
        lead = re.match(r"cd (?:-- )?([^-;&|()<>\n][^\n]*) &&\n", " ".join(words[:3 + (words[1:2] == ["--"])]) + "\n")
        directory = move(cwd, lead[1]) if moves == [0] and lead else None
    for _, _, clause in clauses(words):
        if clause[0] != "git":
            continue
        i, options = scope.git_globals(clause, 1)
        verb, rest = "".join(clause[i:i+1]), clause[i+1:]
        if (verb not in GIT_UPDATES
                or any(name not in ("-C", "-c", "-P", "--no-pager", "--no-optional-locks") for name, _ in options)
                or any(arg in ("-h", "--help", "--dry-run", "--show-current-patch") for arg in rest)
                or verb == "clean" and (
                    not any(re.fullmatch("--force|-[a-zA-Z]*f[a-zA-Z]*", arg) for arg in rest)
                    or any(re.fullmatch("-[a-zA-Z]*n[a-zA-Z]*", arg) for arg in rest))):
            continue
        place = directory
        for name, value in options:
            if name == "-C" and value:
                place = move(place, value)
        try:
            root = workspace.discover(str(place)) if place else None
        except (OSError, RuntimeError, ValueError):
            continue
        for live, rule in profiles.items():
            if root == live:
                return rule["profile"]


def profile_call(command, commands, profiles, foreground, inspected):
    """Only explicit attempts can request a release. Never infer deploy authority."""
    exact = re.fullmatch(r"assurance deployment run ([0-9a-f]{64})", command.strip())
    if exact and foreground:
        return release.Call(rid=exact[1])
    hits = set()
    uncertain = False
    for cmd in commands:
        for offset, end, words in clauses(cmd):
            exe = executable(words[0])
            if exe in {"cd", "pushd", "popd", "cat", "rg", "grep", "ls", "head", "tail", "less", "stat", "echo", "printf"}:
                continue
            if any(executable(w) == "assurance" and words[i+1:i+3] == ["deployment", "run"]
                   for i,w in enumerate(words)):
                return AMBIGUOUS
            # ssh often receives the entire remote systemctl call as one word.
            remote = [tokens(w) for w in words[1:] if "systemctl" in w] if exe in ("ssh","sudo","timeout") else []
            for live, rule in profiles.items():
                extended = dict(rule, scripts=[*rule["scripts"], rule["rollout"]])
                service = False
                for argv in [words, *remote]:
                    if not any(executable(w)=="systemctl" for w in argv):
                        continue
                    service |= (any(w in ACTIONS | {"stop", "disable", "kill"} for w in argv)
                                and any(w.removesuffix(".service") in rule["services"] for w in argv))
                if service:
                    hits.add(rule["profile"])
                    continue
                if not matches(words, extended, {i-offset for i in inspected if offset <= i < end}):
                    continue
                entry_names = {executable(s) for s in extended["scripts"]}
                if (exe in entry_names or (len(words) > 1 and (exe in SHELLS or INTERPRETER.fullmatch(exe))
                                          and executable(words[1]) in entry_names)
                        or any(words[:len(prefix)] == prefix for prefix in rule["commands"])):
                    hits.add(rule["profile"])
                else:
                    uncertain = True
    if len(hits) == 1:
        name = hits.pop()
        start = re.fullmatch(r"systemctl --user start ([a-zA-Z0-9_@.:-]+)", command.strip())
        return release.Call(profile=name, restore=start[1].removesuffix(".service") if start and foreground else "")
    if hits or uncertain:
        return AMBIGUOUS
