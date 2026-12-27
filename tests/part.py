"""Run one of N disjoint parts of the suite, for example python3 -B tests/part.py 1/3."""
from pathlib import Path
import sys
import unittest


def flat(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flat(item)
        else:
            yield item


def pick(items, part, parts):
    """Deal in turn, so slow neighbours spread out and every item has exactly one part."""
    if not 1 <= part <= parts:
        raise ValueError("expected PART/PARTS")
    return items[part-1::parts]


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    part, parts = map(int, sys.argv[1].split("/"))
    loader = unittest.TestLoader()
    everything = list(flat(loader.discover(str(root))))
    mine = pick(everything, part, parts)
    if loader.errors or not mine:
        sys.exit("\n".join(loader.errors) or "no tests found")
    print(f"part {part}/{parts}, {len(mine)} of {len(everything)} tests", flush=True)
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(mine)).wasSuccessful())
