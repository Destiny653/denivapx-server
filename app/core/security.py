from secrets import compare_digest


def token_matches(provided: str, expected: str) -> bool:
    return compare_digest(provided, expected)
