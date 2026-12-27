"""Build the runtime and optionally the source bundle for whole-release review."""
import argparse
import io
from pathlib import Path
import zipfile

from assurance.installation import package
from assurance.storage import atomic, digest


# A frozen field example, never read from the operator's profile or dist/.
SHOWCASE = {
    "showcase": ("README.md",),
    "showcase/profiles": (
        "codex.hooks.json", "antigravity.hooks.json", "hekswerk_reviewer.toml",
        "hekswerk_reviewer.md", "post_compaction_guard.py",
        "test_post_compaction_guard.py", "retired_codex_stop.py",
    ),
    "showcase/trials": (
        "collections.cjs", "command_evidence.py", "cross.cjs", "crossover.json",
        "crossover.md", "crossover.py", "effects.cjs", "exercises.json",
        "ledger_cost.py", "observations.json", "reopen-0.1.5.txt", "replay.py", "rival.cjs",
        "separate.json", "separate_databases.py", "setup.md", "shared.log",
        "timing.cjs", "verification.md",
    ),
    "showcase/trials/patches": (
        "antigravity-catalog.patch", "antigravity-clarified.patch",
        "antigravity-reopen.patch", "codex-catalog.patch",
        "codex-catalog-before-review.patch", "codex-clarified.patch",
        "codex-reopen.patch",
    ),
}


def source_bundle(root):
    files = [root / name for name in (
        ".gitignore", ".gitattributes", ".github/workflows/verify.yml", "LICENSE",
        ".github/dependabot.yml", ".github/ISSUE_TEMPLATE/bug.yml",
        ".github/ISSUE_TEMPLATE/config.yml", "CHANGELOG.md",
        "README.md", "build.py", "START-HERE.html",
    )]
    for folder, entries in SHOWCASE.items():
        files.extend(root / folder / name for name in entries)
    for folder, patterns in (("assurance", ("*.py",)), ("tests", ("*.py",)),
                             ("docs", ("*.md",)), ("evaluation", ("*.py", "*.md", "*.cjs"))):
        for pattern in patterns:
            files.extend((root / folder).glob(pattern))
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for path in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
            if path.resolve() != path or not path.is_file():
                raise ValueError(f"unsafe source entry {path}")
            name = "hekswerk-assured/" + path.relative_to(root).as_posix()
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3  # Match the runtime's fixed ZIP creator on every host.
            archive.writestr(entry, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    return data.getvalue()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="store_true", help="also export the source for review")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    if args.source:
        source = root / "dist/hekswerk-assured-source.zip"
        data = source_bundle(root)
        atomic(source, data)
        print(source, digest(data))
    artifact = root / "dist/assurance.pyz"
    data = package()
    atomic(artifact, data)
    print(artifact, digest(data))
