"""Disposable fixture only. No service manager, database, network or real backups."""
import os
from pathlib import Path
import subprocess
import sys

def main():
    service = Path(os.environ["SIMULATED_SERVICE"])
    live = Path(os.environ["ASSURANCE_LIVE"])
    if service != live.parent/"simulated-service" or live.name != "live" or not service.is_dir():
        raise SystemExit("fixture only")
    online = service/"online"
    if online.read_text() != "45" or (service/"busy").exists():
        raise SystemExit("not ready")
    cli = [os.environ["ASSURANCE_CLI"], "deployment"]
    env = {k:v for k,v in os.environ.items() if not k.startswith(("GIT_", "ASSURANCE_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    release = sys.argv[1]
    revision = os.environ["ASSURANCE_TO"]
    # All checks before this point must leave the running system alone.
    subprocess.run([*cli, "check", release, "--running", "example-city"], check=True)
    try:
        with (service/"stops").open("a") as out:
            out.write("1")
        online.write_text("0")
        if (service/"crash").exists():
            os._exit(19)
        backup = service/"backup"
        backup.write_bytes((live/"version").read_bytes())
        if backup.read_bytes() != (live/"version").read_bytes() or (service/"fail").exists():
            raise SystemExit("backup or activation failed")
        subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull, "merge", "--ff-only", revision],
                       cwd=live, check=True, env=env)
        if (live/"version").read_bytes() != (Path(__file__).parents[1]/"version").read_bytes():
            raise SystemExit("service version mismatch")
    finally:
        online.write_text("45")
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=live, env=env, text=True).strip()
    if actual != revision or online.read_text() != "45":
        raise SystemExit("health check failed")
    subprocess.run([*cli, "finish", release, actual, "--healthy"], check=True)

if __name__ == "__main__":
    main()
