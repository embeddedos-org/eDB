"""The routes that need no login are the ones architecture.md lists."""

import re
from pathlib import Path

DOC = Path(__file__).parents[2] / "docs" / "architecture.md"


def test_public_routes(app_client):
    sentence = re.search(r"^.*?Admin, and ebot\. (.*?) need no login\.", DOC.read_text("utf-8"), re.M)
    assert sentence is not None
    public = {
        f"{method.upper()} {path}"
        for path, operations in app_client.app.openapi()["paths"].items()
        for method, operation in operations.items()
        if "security" not in operation
    }
    assert set(re.findall(r"`(.+?)`", sentence[1])) == public
