"""Conservative text checks for the fictional evidence boundary, not general PII detection."""
import re

_PRIVATE = re.compile(
    r"\b(?:api[ _-]?key|password|passcode|access[ _-]?token|refresh[ _-]?token|"
    r"authorization|secret|ssn|social security(?: number)?|employee[ _-]?id|"
    r"personal (?:phone|email|address))\s*[:=]|\b\d{3}-\d{2}-\d{4}\b|"
    r"\b(?:Bearer\s+[A-Za-z0-9._-]{12,}|(?:sk|ghp|github_pat)[_-][A-Za-z0-9_-]{12,})\b|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----", re.I,
)
_EXTERNAL = re.compile(
    r"https?://|[\w.+-]+@[\w.-]+\.[a-z]{2,}|"
    r"(?<!\d)(?:\+?1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]\d{3}[ .-]\d{4}(?!\d)", re.I,
)


def contains_private_text(value, *, external=False):
    return bool(_PRIVATE.search(value) or (external and _EXTERNAL.search(value)))
