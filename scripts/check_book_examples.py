"""Run the Python examples in docs/book/book.md, so they cannot drift from the code (eDB#417).

The blocks run in the order the book gives them, in one namespace and one empty folder, the
way a reader who follows the book from the top would run them: a later block may use a name or
a database that an earlier one created. The first failing block stops the run, and the error
names the heading and block it is in. A block that needs something CI does not have (a real
API key) is skipped; see SKIP_MARKERS.

The runner reports its progress in a file, not on stdout or stderr, so what a block prints
cannot change the report, and a block that ends the process early is caught: the run only
passes if every block was reached, the runner wrote its final line, and it exited with status 0.

Trust: the blocks are written by the repository's maintainers and run as this job's user. The
progress file is in the same process, so a block could forge it; this check guards against the
book drifting from the code, not against a hostile book.

Usage: python scripts/check_book_examples.py [path/to/book.md]
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_BOOK = REPO / "docs" / "book" / "book.md"

# A block containing one of these is not run. Each needs something CI does not have.
SKIP_MARKERS = (
    'os.environ["OPENAI_API_KEY"]',  # §14.5: a real OpenAI key
)

# The whole run; the job's 20-minute limit also has to cover installing eDB.
TIMEOUT_SECONDS = 600

_FENCE_OPEN = re.compile(r"^(`{3,}|~{3,})(.*)$")
_RUNNABLE = ("python", "python3", "py")

# Runs the blocks in order, in one namespace, reading them from argv[1]. After each step it
# writes its progress to argv[2] (through a temporary file, so a kill never leaves it half
# written). It writes "complete" only after the last block, so a block that ends the process
# early (os._exit) leaves it unset.
_RUNNER = r"""
import json, os, sys, traceback
blocks = json.load(open(sys.argv[1], encoding="utf-8"))
progress_path = sys.argv[2]
progress = {"started": 0, "finished": 0, "error": None, "complete": False}

def record():
    temporary = progress_path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as out:
        json.dump(progress, out)
    os.replace(temporary, progress_path)

namespace = {"__name__": "__main__"}
for number, source in enumerate(blocks, 1):
    progress["started"] = number
    record()
    try:
        exec(compile(source, f"block {number}", "exec"), namespace)
    except SystemExit as stop:
        if stop.code not in (None, 0):
            progress["error"] = f"block exited with status {stop.code!r}"
            record()
            sys.exit(1)
    except BaseException:
        progress["error"] = traceback.format_exc()
        record()
        sys.exit(1)
    progress["finished"] = number
    record()
progress["complete"] = True
record()
"""


def parse_book(text: str) -> tuple[list[tuple[str, str]], int]:
    """The book's runnable Python blocks, in order, as (heading, source) pairs, and how many
    were skipped because they need something CI does not have.

    A heading is a level-1 ``# `` line outside a code fence. A closing fence is a line of
    the same character as its opener, at least as long, indented at most three spaces.
    The parser raises ValueError rather than skip anything it cannot read: an indented
    opening fence, an unclosed fence, a Python fence with an unknown language (such as
    ``pycon``), or a book with no runnable blocks at all.
    """
    pairs: list[tuple[str, str]] = []
    skipped = 0
    heading = "(before the first heading)"
    fence = ""
    language = ""
    body: list[str] = []
    for number, line in enumerate(text.splitlines(), 1):
        if fence:
            stripped = line.strip()
            expanded = line.expandtabs(4)
            indent = len(expanded) - len(expanded.lstrip(" "))
            closes = indent <= 3 and len(stripped) >= len(fence) and set(stripped) == {fence[0]}
            if closes:
                if language in _RUNNABLE:
                    source = "\n".join(body) + "\n"
                    if any(marker in source for marker in SKIP_MARKERS):
                        skipped += 1
                    else:
                        pairs.append((heading, source))
                fence = ""
            else:
                body.append(line)
            continue
        opening = _FENCE_OPEN.match(line)
        if opening is not None:
            fence, info = opening.group(1), opening.group(2).strip()
            words = info.split()
            language = words[0].lower() if words else ""
            if ("py" in language or "python" in language) and language not in _RUNNABLE:
                raise ValueError(f"line {number}: unknown Python fence {info!r}")
            body = []
        elif line.lstrip().startswith(("```", "~~~")):
            raise ValueError(f"line {number}: an indented code fence is not supported: {line!r}")
        elif line.startswith("# "):
            heading = line
    if fence:
        raise ValueError(f"a code fence opened for {language or 'no language'} is never closed")
    return pairs, skipped


def book_blocks(text: str) -> list[tuple[str, str]]:
    """The runnable blocks of the book, as parse_book() returns them, without the count."""
    return parse_book(text)[0]


def _describe(pairs: list[tuple[str, str]], number: int, detail: str) -> str:
    """The error text: the heading and block that failed, then what happened."""
    if not 1 <= number <= len(pairs):
        return detail
    heading, source = pairs[number - 1]
    first_line = source.strip().splitlines()[0] if source.strip() else ""
    return f"{heading}\n  block {number}: {first_line}\n{detail}"


def _read_progress(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def run(pairs: list[tuple[str, str]], src: Path) -> str | None:
    """Run every block. Return None if all pass, else the error text, naming the failing block."""
    if not pairs:
        return "no runnable Python blocks were found in the book"
    with tempfile.TemporaryDirectory(prefix="book-examples-") as folder:
        sources = Path(folder) / "blocks.json"
        progress_file = Path(folder) / "progress.json"
        sources.write_text(json.dumps([source for _, source in pairs]), encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(src))
        try:
            result = subprocess.run(
                [sys.executable, "-c", _RUNNER, str(sources), str(progress_file)],
                cwd=folder,
                env=env,
                capture_output=True,
                text=True,
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            started = _read_progress(progress_file).get("started", 0)
            return _describe(pairs, started, f"timed out after {TIMEOUT_SECONDS} seconds")
        # Read the progress here: the folder is deleted when this block ends.
        progress = _read_progress(progress_file)
    started = progress.get("started", 0)
    stderr = result.stderr.strip()
    if progress.get("error") is not None:
        return _describe(pairs, started, progress["error"])
    if not progress.get("complete"):
        detail = (
            f"the run stopped after block {progress.get('finished', 0)} "
            f"without finishing (exit status {result.returncode})"
        )
        return _describe(pairs, started, f"{detail}\n{stderr}".rstrip())
    if result.returncode != 0:
        detail = f"the run finished but the process exited with status {result.returncode}"
        return _describe(pairs, started, f"{detail}\n{stderr}".rstrip())
    return None


def main(argv: list[str]) -> int:
    book = Path(argv[1]) if len(argv) > 1 else DEFAULT_BOOK
    try:
        pairs, skipped = parse_book(book.read_text(encoding="utf-8"))
    except ValueError as problem:
        print(f"cannot read {book}: {problem}", file=sys.stderr)
        return 1
    error = run(pairs, REPO / "src")
    if error is not None:
        print(error, file=sys.stderr)
        return 1
    print(f"All {len(pairs)} Python block(s) in the book ran; {skipped} skipped.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
