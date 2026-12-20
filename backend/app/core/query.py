"""Small query helpers shared by list endpoints."""


def like_pattern(term: str) -> str:
    """Case-insensitive substring pattern with LIKE wildcards escaped (used with a bound parameter)."""
    escaped = term.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
