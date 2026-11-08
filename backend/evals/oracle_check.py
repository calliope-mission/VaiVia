"""CI import check for the independently provided reference/oracle package."""

import ast
from pathlib import Path


def check(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    forbidden = ("catalogue_query", "vaivia_routes", "chat.catalogue", "evals.fixtures")
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        if isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        if any(
            name == prefix or name.startswith(prefix + ".")
            for name in names
            for prefix in forbidden
        ):
            raise ValueError("oracle imports an implementation/filter module")
