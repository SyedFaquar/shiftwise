"""Detect sum() calls over running-balance columns, including nested expressions."""

from __future__ import annotations

import re

BALANCE_TOKEN_RE = re.compile(r"(?:balance|still_owed|outstanding|running)", re.IGNORECASE)
SUM_START_RE = re.compile(r"\bsum\s*\(", re.IGNORECASE)


def find_balance_sums(sql: str) -> list[str]:
    """Return sum(...) snippets whose argument mentions a balance column."""
    hits: list[str] = []
    cursor = 0
    while True:
        match = SUM_START_RE.search(sql, cursor)
        if match is None:
            return hits
        open_at = match.end() - 1
        depth = 0
        index = open_at
        while index < len(sql):
            char = sql[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    argument = sql[open_at + 1 : index]
                    if BALANCE_TOKEN_RE.search(argument):
                        hits.append(sql[match.start() : index + 1])
                    cursor = index + 1
                    break
            index += 1
        else:
            return hits
