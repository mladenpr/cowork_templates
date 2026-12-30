"""_layout.py — the folder names of a `cowork` project, and the start-up check.

Shared by every tool in this folder, so no tool repeats a folder name. The
public interface is fixed: the constants below, `find_root`, `check_startup`,
`check_links`, `one_look` and `StartupError`.

The start-up text
-----------------
`CLAUDE.md` and `AGENTS.md` carry the same text, because some programs load one
by themselves and some the other, and neither follows a pointer. Both are
generated from `80_tools/STARTUP.md` with the values in
`00_AI_context/TEMPLATE.json`. Every tool that writes calls `check_startup`
first. It compares both files with the text generated afresh, not with each
other: two matching copies from an older version must not pass. It also refuses
a project that holds a link: what is written or moved there lands elsewhere.

`python3 80_tools/startup.py` runs the check, and rewrites the two files with
`--write`.
"""

import contextlib
import hashlib
import json
import os
import re
from pathlib import Path

CONTEXT = "00_AI_context"
CONTRACT = "10_contract"        # made on first need
BASIS = "20_basis"
EXCHANGE = "30_exchange"
REVISIONS = "40_revisions"      # made on first need
WORKING = "50_working"
TOOLS = "80_tools"
TEMP = "90_temp"
INBOX = "_inbox"
TO_DELETE = "_to_delete"

FROZEN_ZONES = (CONTRACT, BASIS, EXCHANGE, REVISIONS)

# The records of the frozen zones, not documents in them: they grow with every
# event, so they are never hashed as frozen files.
LOG_FILES = (
    f"{EXCHANGE}/LOG.jsonl", f"{REVISIONS}/LOG.jsonl",
    f"{EXCHANGE}/LOG.md", f"{REVISIONS}/LOG.md",
)

_STAMP = f"{CONTEXT}/TEMPLATE.json"
_SOURCE = f"{TOOLS}/STARTUP.md"
_STARTUP_FILES = ("CLAUDE.md", "AGENTS.md")
_LOOKED = "COWORK_LINKS_CHECKED"  # set by one_look, for the tools a command runs
# [[NAME]], not {{NAME}}: new_project.py fills the latter in every text file it
# copies, and this source has to keep its blanks to be generated from again.
_BLANK = re.compile(r"\[\[([A-Z_]+)\]\]")


class StartupError(Exception):
    """The start-up files cannot be relied on; `reason` says why."""

    word = "START-UP FILES"  # what the scan prints before the reason

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class LinkFound(StartupError):
    """Something in the project is a link."""

    word = "LINK"


def find_root(start):
    """The project root at or above `start` (a file or a folder), as a Path."""
    here = Path(start).expanduser().resolve()
    for folder in (here, *here.parents):
        if (folder / _STAMP).is_file() and (folder / TOOLS).is_dir():
            return folder
    raise FileNotFoundError(
        f"No cowork project at or above {here}: no folder there holds both "
        f"{_STAMP} and {TOOLS}/")


def check_startup(root):
    """Return None if both start-up files are as generated, and nothing in the
    project is a link. Else raise."""
    expected = _expected_startup(root)
    for name in _STARTUP_FILES:
        try:
            found = (Path(root) / name).read_bytes()
        except FileNotFoundError:
            raise StartupError(_advice(f"{name} is missing")) from None
        except OSError as error:
            raise StartupError(f"{name} cannot be read: {error}") from None
        # A sync client or an editor may change line endings; the words are
        # what a session reads.
        if found.replace(b"\r\n", b"\n") != expected:
            raise StartupError(_advice(
                f"{name} is not the start-up text of the installed version "
                f"(changed, or left from an older version)"))
    if os.environ.get(_LOOKED) != str(root):
        check_links(root)


def check_links(root):
    """Raise if anything in the project is a link."""
    for folder, dirs, files in os.walk(root):
        for path in (Path(folder) / name for name in dirs + files):
            if path.is_symlink():
                raise LinkFound(
                    f"{path.relative_to(root).as_posix()} is a link. Files and "
                    f"folders of a project must be real. Nothing was written. Ask "
                    f"the user to replace it")


@contextlib.contextmanager
def one_look(root):
    """Look for links now, and not again within this command or the tools it runs.
    The tree may be large, and every step calls `check_startup`."""
    check_links(root)
    earlier = os.environ.get(_LOOKED)
    os.environ[_LOOKED] = str(root)
    try:
        yield
    finally:
        del os.environ[_LOOKED]
        if earlier is not None:
            os.environ[_LOOKED] = earlier


def _advice(reason):
    return (f"{reason}. Nothing was written. To restore both files: "
            f"{TOOLS}/startup.py --write")


def _read_stamp(root):
    try:
        stamp = json.loads((Path(root) / _STAMP).read_text(encoding="utf-8"))
        # Touch what the callers need, so a damaged stamp fails here.
        stamp["version"], stamp["mapping"].items(), stamp["scaffolding"].items()
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise StartupError(f"{_STAMP} is missing or damaged "
                           f"({type(error).__name__}: {error})") from None
    return stamp


def _expected_startup(root):
    """The bytes both start-up files must hold, generated from the source."""
    stamp = _read_stamp(root)
    try:
        source = (Path(root) / _SOURCE).read_bytes()
    except OSError as error:
        raise StartupError(f"{_SOURCE} cannot be read: {error}") from None
    # Without this, an edited source and two files generated from it agree.
    if hashlib.sha256(source).hexdigest() != stamp["scaffolding"].get(_SOURCE):
        raise StartupError(f"{_SOURCE} is not the file that version "
                           f"{stamp['version']} installed; restore it from the "
                           f"template")
    values = dict(stamp["mapping"], TEMPLATE_VERSION=stamp["version"])

    def fill(match):
        key = match.group(1)
        if key not in values:
            raise StartupError(f"{_STAMP} has no value for {key}")
        return str(values[key]) or "not recorded"

    text = source.decode("utf-8").replace("\r\n", "\n")
    return _BLANK.sub(fill, text).encode("utf-8")
