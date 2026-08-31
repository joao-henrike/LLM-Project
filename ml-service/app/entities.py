"""
Lightweight, regex-based entity extraction for log lines.

We deliberately avoid a heavyweight NER model (e.g. spaCy) here: the whole
point of the ML service is to stay small, fast, and GPU-free (see
EMBEDDING_MODEL_NAME in embeddings.py). Regexes cover the entities that
actually show up in application/system logs and cost near-zero latency.
"""
import re
from typing import Dict, List

PATTERNS: Dict[str, re.Pattern] = {
    "ip_address": re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"),
    "email": re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    "url": re.compile(r"https?://[^\s'\"<>]+"),
    "uuid": re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"),
    "http_status": re.compile(r"(?<!\d)(?:1\d{2}|2\d{2}|3\d{2}|4\d{2}|5\d{2})(?!\d)"),
    "file_path": re.compile(r"(?:/[\w.\-]+){2,}\.\w+"),
    "iso_timestamp": re.compile(
        r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?"
    ),
}


def extract_entities(text: str) -> Dict[str, List[str]]:
    """Return {entity_type: [distinct matches in order of first appearance]}.

    Only keys with at least one match are included, so a "clean" log line
    (e.g. a plain human-readable message with nothing structured in it)
    returns an empty dict rather than a dict full of empty lists.
    """
    found: Dict[str, List[str]] = {}
    for name, pattern in PATTERNS.items():
        seen: List[str] = []
        for match in pattern.findall(text):
            if match not in seen:
                seen.append(match)
        if seen:
            found[name] = seen
    return found
