#!/usr/bin/env python3
"""startup.py — check, or rewrite, the two start-up files.

    python3 80_tools/startup.py            # check CLAUDE.md and AGENTS.md
    python3 80_tools/startup.py --write    # generate both again

On Windows use `py -3` in place of `python3`.

Both files are generated from `80_tools/STARTUP.md` and the values in
`00_AI_context/TEMPLATE.json`. Rules for one project belong in
`00_AI_context/PROJECT.md`, not in these files. `--write` moves a file that
differs into `_to_delete/` before it writes the new one, so nothing that was
typed into it is lost.
"""

import argparse
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ in a synced folder
import _layout  # noqa: E402

BUDGET = 8 * 1024  # bytes; every session pays for this text


def set_aside(root, name):
    """Move a start-up file into _to_delete/ under a free name."""
    staging = root / _layout.TO_DELETE
    staging.mkdir(exist_ok=True)
    stem, ext = os.path.splitext(name)
    n = 1
    while (staging / f"{stem}-replaced-{n}{ext}").exists():
        n += 1
    target = staging / f"{stem}-replaced-{n}{ext}"
    os.rename(root / name, target)
    return target.relative_to(root).as_posix()


def write(root):
    """Generate both files. Returns lines saying what was done."""
    _layout.check_links(root)
    expected = _layout._expected_startup(root)
    if len(expected) > BUDGET:
        raise _layout.StartupError(
            f"the start-up text would be {len(expected)} bytes, over the "
            f"budget of {BUDGET}; shorten the project name, company or client")
    done = []
    for name in _layout._STARTUP_FILES:
        path = root / name
        if path.exists():
            if path.read_bytes() == expected:
                continue
            done.append(f"{name}: earlier file moved to {set_aside(root, name)}")
        tmp = root / f"{name}.tmp"
        tmp.write_bytes(expected)
        os.replace(tmp, path)
        done.append(f"{name}: written")
    return done


def main():
    ap = argparse.ArgumentParser(
        description="Check or rewrite CLAUDE.md and AGENTS.md.")
    ap.add_argument("root", nargs="?", help="project folder (default: this one)")
    ap.add_argument("--write", action="store_true", help="generate both files again")
    args = ap.parse_args()
    try:
        root = _layout.find_root(args.root or __file__)
        if args.write:
            print("\n".join(write(root)) or "Both files were already right.")
        _layout.check_startup(root)
    except (_layout.StartupError, OSError) as error:
        print(f"{getattr(error, 'word', 'START-UP FILES')}: {error}", file=sys.stderr)
        return 2
    print("CLAUDE.md and AGENTS.md match the installed version.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
