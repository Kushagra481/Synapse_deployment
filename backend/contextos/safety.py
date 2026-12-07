"""Secret-content detection shared by the framework and the repository indexer."""
from __future__ import annotations

import re

SECRET_CONTENT_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
    re.compile(r"(?i)\bauthorization\s*:\s*bearer\s+[A-Za-z0-9._~-]{24,}"),
    re.compile(r"\bsk-(?:live|prod)-[A-Za-z0-9_-]{16,}\b"),
    re.compile(
        r"(?i)\b(?:api[_-]?key|client[_-]?secret|password|access[_-]?token)"
        r"\s*[:=]\s*['\"][^'\"]{20,}['\"]"
    ),
)


def contains_secret(content: str) -> bool:
    """Return True if ``content`` matches a known credential pattern.

    This is a heuristic filter for common key formats, not a guarantee that
    text is free of sensitive data.
    """
    return any(pattern.search(content) for pattern in SECRET_CONTENT_PATTERNS)
