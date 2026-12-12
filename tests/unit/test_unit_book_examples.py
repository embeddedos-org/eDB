"""The book-examples checker reads the Python blocks in order and reports where a failure is (eDB#417)."""

import importlib.util
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "check_book_examples", REPO / "scripts" / "check_book_examples.py"
)
checker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checker)

FENCE = "```"


def _book(*lines: str) -> str:
    return "\n".join(lines)


def _chapter(title: str, *blocks: str) -> str:
    lines = [f"# Chapter {title}", ""]
    for block in blocks:
        lines += [f"{FENCE}python", block.rstrip("\n"), FENCE, ""]
    return "\n".join(lines)


def test_blocks_come_in_book_order_with_their_heading():
    text = _book(_chapter("1: One", "x = 1\n", "y = 2\n"), _chapter("2: Two", "z = 3\n"))
    assert checker.book_blocks(text) == [
        ("# Chapter 1: One", "x = 1\n"),
        ("# Chapter 1: One", "y = 2\n"),
        ("# Chapter 2: Two", "z = 3\n"),
    ]


def test_only_python_fences_are_taken():
    text = _book(
        _chapter("1: One", "a = 1\n"),
        f"{FENCE}bash",
        "echo not python",
        FENCE,
        f"{FENCE}json",
        "{}",
        FENCE,
    )
    assert [src for _, src in checker.book_blocks(text)] == ["a = 1\n"]


@pytest.mark.parametrize("info", ["py", "Python", "PYTHON", "python3", "python title=x"])
def test_python_fences_with_other_spellings_are_taken(info):
    text = _book("# Chapter 1", "", f"{FENCE}{info}", "x = 1", FENCE)
    assert checker.book_blocks(text) == [("# Chapter 1", "x = 1\n")]


@pytest.mark.parametrize("info", ["pycon", "python-repl"])
def test_an_unknown_python_fence_is_an_error_not_a_skip(info):
    text = _book("# Chapter 1", "", f"{FENCE}{info}", "x = 1", FENCE)
    with pytest.raises(ValueError, match="unknown Python fence"):
        checker.book_blocks(text)


def test_a_book_with_no_runnable_block_is_an_error(tmp_path, capsys):
    book = tmp_path / "empty.md"
    book.write_text(_book("# Chapter 1", "", f"{FENCE}bash", "echo hi", FENCE), encoding="utf-8")
    assert checker.main(["check", str(book)]) == 1
    assert "no runnable Python blocks" in capsys.readouterr().err


def test_a_heading_inside_a_code_block_does_not_start_a_chapter():
    text = _book(
        "# Chapter 1",
        "",
        f"{FENCE}python",
        "x = 1",
        "# Chapter 1 notes",
        "y = 2",
        FENCE,
        "",
        f"{FENCE}python",
        "z = 3",
        FENCE,
    )
    assert checker.book_blocks(text) == [
        ("# Chapter 1", "x = 1\n# Chapter 1 notes\ny = 2\n"),
        ("# Chapter 1", "z = 3\n"),
    ]


def test_an_indented_line_that_looks_like_a_fence_does_not_close_the_block():
    text = _book(
        "# Chapter 1",
        f"{FENCE}python",
        "x = 1",
        "    " + FENCE,
        "y = 2",
        FENCE,
        "# Chapter 2",
        f"{FENCE}python",
        "raise ValueError('chapter two runs')",
        FENCE,
    )
    assert checker.book_blocks(text) == [
        ("# Chapter 1", "x = 1\n    ```\ny = 2\n"),
        ("# Chapter 2", "raise ValueError('chapter two runs')\n"),
    ]


def test_a_longer_fence_is_closed_only_by_one_at_least_as_long():
    text = _book(
        "# Chapter 1",
        f"{FENCE}{FENCE[0]}python",
        "x = 1",
        FENCE,
        "still inside",
        f"{FENCE}{FENCE[0]}",
        "# Chapter 2",
        f"{FENCE}python",
        "y = 2",
        FENCE,
    )
    assert checker.book_blocks(text) == [
        ("# Chapter 1", "x = 1\n```\nstill inside\n"),
        ("# Chapter 2", "y = 2\n"),
    ]


def test_a_block_before_any_heading_is_not_dropped():
    text = _book(f"{FENCE}python", "early = 1", FENCE, "", _chapter("1: One", "late = 2\n"))
    assert checker.book_blocks(text) == [
        ("(before the first heading)", "early = 1\n"),
        ("# Chapter 1: One", "late = 2\n"),
    ]


def test_an_indented_opening_fence_is_an_error_not_a_silent_skip():
    text = _book("# Chapter 1", "", "- a list item", f"   {FENCE}python", "x = 1", f"   {FENCE}")
    with pytest.raises(ValueError, match="indented code fence"):
        checker.book_blocks(text)


def test_an_unclosed_fence_is_an_error_not_a_silent_skip():
    text = _book("# Chapter 1", "", f"{FENCE}python", "x = 1")
    with pytest.raises(ValueError, match="never closed"):
        checker.book_blocks(text)


def test_a_skipped_block_is_not_returned_and_is_counted():
    skipped = 'import os\nkey = os.environ["OPENAI_API_KEY"]\n'
    text = _chapter("1: One", skipped, "kept = 1\n")
    assert checker.parse_book(text) == ([("# Chapter 1: One", "kept = 1\n")], 1)


def test_a_passing_book_returns_no_error():
    pairs = [("# Chapter 1", "x = 1\n"), ("# Chapter 1", "assert x == 1\n")]
    assert checker.run(pairs, REPO / "src") is None


def test_a_later_block_can_use_an_earlier_one():
    pairs = [("# Chapter 1", "x = 1\n"), ("# Chapter 2", "assert x == 1\n")]
    assert checker.run(pairs, REPO / "src") is None


def test_a_failing_block_is_reported_with_its_heading_and_number(tmp_path):
    ran = tmp_path / "block3-ran"
    pairs = [
        ("# Chapter 1", "x = 1\n"),
        ("# Chapter 2", "raise ValueError('boom')\n"),
        ("# Chapter 3", f"open({str(ran)!r}, 'w').close()\n"),
    ]
    error = checker.run(pairs, REPO / "src")
    assert error is not None
    assert error.startswith("# Chapter 2\n  block 2: raise ValueError('boom')")
    assert "ValueError: boom" in error
    assert not ran.exists(), "block 3 must not run after block 2 fails"


def test_a_block_that_exits_with_0_lets_the_run_continue():
    pairs = [("# Chapter 1", "import sys\nsys.exit(0)\n"), ("# Chapter 2", "ran = 1\n")]
    assert checker.run(pairs, REPO / "src") is None


def test_a_block_that_exits_with_an_error_status_fails_the_run():
    pairs = [("# Chapter 1", "import sys\nsys.exit(1)\n"), ("# Chapter 2", "x = 1\n")]
    error = checker.run(pairs, REPO / "src")
    assert error is not None
    assert error.startswith("# Chapter 1\n  block 1: import sys")
    assert "exited with status 1" in error


def test_a_block_that_ends_the_process_cannot_pass_the_run():
    pairs = [
        ("# Chapter 1", "import os\nos._exit(0)\n"),
        ("# Chapter 2", "raise ValueError('never reached')\n"),
    ]
    error = checker.run(pairs, REPO / "src")
    assert error is not None
    assert error.startswith("# Chapter 1\n  block 1: import os")
    assert "without finishing" in error


def test_a_block_that_ends_the_process_reports_what_it_printed_to_stderr():
    pairs = [("# Chapter 1", "import os, sys\nprint('last words', file=sys.stderr)\nos._exit(0)\n")]
    error = checker.run(pairs, REPO / "src")
    assert error is not None
    assert "last words" in error


def test_a_process_that_exits_nonzero_after_the_last_block_fails_the_run():
    pairs = [("# Chapter 1", "import atexit, os\natexit.register(os._exit, 1)\n")]
    error = checker.run(pairs, REPO / "src")
    assert error is not None
    assert "exited with status 1" in error


def test_a_block_that_prints_a_fake_report_cannot_change_the_report():
    pairs = [
        ("# Chapter 1", "import sys\nprint('block 7 failed: fake', file=sys.stderr)\n"),
        ("# Chapter 2", "raise ValueError('real')\n"),
    ]
    error = checker.run(pairs, REPO / "src")
    assert error is not None
    assert error.startswith("# Chapter 2\n  block 2: raise ValueError('real')")


def test_a_block_that_hides_its_stderr_still_gets_a_report():
    pairs = [
        ("# Chapter 1", "import sys\nsys.stderr = open('/dev/null', 'w')\nraise ValueError('x')\n")
    ]
    error = checker.run(pairs, REPO / "src")
    assert error is not None
    assert error.startswith("# Chapter 1\n  block 1: import sys")


def test_a_real_timeout_names_the_block_that_was_running(monkeypatch):
    monkeypatch.setattr(checker, "TIMEOUT_SECONDS", 2)
    pairs = [("# Chapter 1", "x = 1\n"), ("# Chapter 2", "import time\ntime.sleep(60)\n")]
    error = checker.run(pairs, REPO / "src")
    assert error is not None
    assert error.startswith("# Chapter 2\n  block 2: import time")
    assert "timed out after 2 seconds" in error


def test_a_runner_failure_before_any_block_is_reported(monkeypatch):
    fake = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="runner died")
    monkeypatch.setattr(checker.subprocess, "run", lambda *a, **k: fake)
    error = checker.run([("# Chapter 1", "x = 1\n")], REPO / "src")
    assert error is not None
    assert "without finishing" in error
    assert "runner died" in error


def test_main_returns_1_for_a_failing_book_and_0_for_a_passing_one(tmp_path, capsys):
    bad = tmp_path / "bad.md"
    bad.write_text(_book(_chapter("1: One", "raise RuntimeError('x')\n")), encoding="utf-8")
    assert checker.main(["check", str(bad)]) == 1
    assert "block 1" in capsys.readouterr().err

    good = tmp_path / "good.md"
    good.write_text(_book(_chapter("1: One", "value = 1\n")), encoding="utf-8")
    assert checker.main(["check", str(good)]) == 0
    assert "0 skipped" in capsys.readouterr().out


def test_main_reports_a_book_it_cannot_read(tmp_path, capsys):
    bad = tmp_path / "bad.md"
    bad.write_text(_book("# Chapter 1", f"{FENCE}python", "x = 1"), encoding="utf-8")
    assert checker.main(["check", str(bad)]) == 1
    assert "never closed" in capsys.readouterr().err


def test_run_as_a_script_exits_with_the_checker_status(tmp_path, monkeypatch):
    good = tmp_path / "good.md"
    good.write_text(_book(_chapter("1: One", "value = 1\n")), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["check_book_examples.py", str(good)])
    with pytest.raises(SystemExit) as stop:
        runpy.run_path(str(REPO / "scripts" / "check_book_examples.py"), run_name="__main__")
    assert stop.value.code == 0


def test_a_tab_indented_line_that_looks_like_a_fence_does_not_close_the_block():
    text = _book(
        "# Chapter 1",
        f"{FENCE}python",
        "x = 1",
        "\t" + FENCE,
        "raise RuntimeError('still in chapter one')",
        FENCE,
        "# Chapter 2",
        f"{FENCE}python",
        "y = 2",
        FENCE,
    )
    assert checker.book_blocks(text) == [
        ("# Chapter 1", "x = 1\n\t```\nraise RuntimeError('still in chapter one')\n"),
        ("# Chapter 2", "y = 2\n"),
    ]


@pytest.mark.parametrize("info", ["ipython", "{.python}", "jupyter-python", "pytest"])
def test_other_python_like_fences_are_errors_not_skips(info):
    text = _book("# Chapter 1", "", f"{FENCE}{info}", "raise RuntimeError('x')", FENCE)
    with pytest.raises(ValueError, match="unknown Python fence"):
        checker.book_blocks(text)


def test_a_block_guarded_by_name_main_runs_as_it_would_for_a_reader():
    pairs = [("# Chapter 1", 'if __name__ == "__main__":\n    raise ValueError("ran")\n')]
    error = checker.run(pairs, REPO / "src")
    assert error is not None
    assert "ValueError: ran" in error
