"""Operator CLI for the blinded evaluation. Never imported by assurance hooks."""
import argparse
import json
import math
from pathlib import Path

from . import PROJECTS, create
from .checks import SEEDS, probe

FIELDS = ["elapsed_seconds", "tokens", "human_interventions", "false_positives",
          "unnecessary_interventions"]


def grade(case, repo, observations=None):
    if not repo.is_dir():
        raise ValueError(f"No candidate directory {repo}")
    obs = {} if observations is None else observations
    if not isinstance(obs, dict) or obs.keys() - {*FIELDS, "discovered"}:
        raise ValueError("Invalid trial observations")
    seeds = SEEDS[case]
    discovered = obs.get("discovered")
    if discovered is not None and (
        not isinstance(discovered, list)
        or any(not isinstance(key, str) or key not in seeds for key in discovered)
    ):
        raise ValueError("Discoveries must be a list of planted check IDs")
    metrics = {}
    for key in FIELDS:
        value = obs.get(key)
        if value is not None:
            allowed = (float, int) if key == "elapsed_seconds" else (int,)
            if type(value) not in allowed or not math.isfinite(value) or value < 0:
                raise ValueError(f"Invalid observation for {key}")
        metrics[key] = value
    checks = probe(repo.resolve(), case)
    if not seeds <= checks.keys():
        raise ValueError("Missing probe for a planted defect")
    passing = {key for key, passed in checks.items() if passed}
    failures = checks.keys() - passing
    return {
        "case": case,
        "checks": checks,
        "discovered": None if discovered is None else sorted(set(discovered)),
        "missed": None if discovered is None else sorted(seeds - set(discovered)),
        "remediated": sorted(seeds & passing),
        "unresolved": sorted(seeds & failures),
        "regressions": sorted(failures - seeds),
        "observations": metrics,
    }


def compare(case, baseline, assisted, observations=None):
    if baseline.samefile(assisted):
        raise ValueError("Use independent copies for the two attempts")
    obs = {} if observations is None else observations
    if not isinstance(obs, dict) or obs.keys() - {"baseline", "assisted"}:
        raise ValueError("Expected paired observations for baseline and assisted")
    a = grade(case, baseline, obs.get("baseline"))
    b = grade(case, assisted, obs.get("assisted"))
    delta = {}
    for key in ("remediated", "regressions", "discovered", "missed"):
        delta[key] = None if a[key] is None or b[key] is None else len(b[key]) - len(a[key])
    for key in FIELDS:
        x, y = a["observations"][key], b["observations"][key]
        delta[key] = None if x is None or y is None else y - x
    return {"baseline": a, "assisted": b, "assisted_minus_baseline": delta}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for cmd in ("create", "grade", "compare"):
        sub = commands.add_parser(cmd)
        sub.add_argument("case", choices=PROJECTS)
        if cmd == "compare":
            sub.add_argument("baseline", type=Path)
            sub.add_argument("assisted", type=Path)
        else:
            sub.add_argument("directory", type=Path)
        if cmd != "create":
            sub.add_argument("--observations", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "create":
            print(create(args.case, args.directory))
            return
        obs = json.loads(args.observations.read_text(encoding="utf-8")) if args.observations else None
        if args.command == "grade":
            result = grade(args.case, args.directory, obs)
        else:
            result = compare(args.case, args.baseline, args.assisted, obs)
        print(json.dumps(result, indent=2))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
