"""The library example in getting-started.md runs and prints what it says."""

import ast
import re
from pathlib import Path

DOC = Path(__file__).parents[2] / "docs" / "getting-started.md"


def test_the_example_prints_its_comments(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)  # it opens my_app.db
    match = re.search(r"```python\n(.*?)```", DOC.read_text(encoding="utf-8"), re.S)
    assert match is not None
    code = match[1]
    exec(compile(code, str(DOC), "exec"), {})
    printed = capsys.readouterr().out.splitlines()
    said = re.findall(r"^print\(.*\)  # (.+)$", code, re.M)
    assert len(printed) == len(said) >= 7
    for line, comment in zip(printed, said, strict=True):
        if comment != "UUID":
            assert ast.literal_eval(line) == ast.literal_eval(comment)
