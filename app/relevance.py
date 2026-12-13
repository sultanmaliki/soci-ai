"""Transparent topic and keyword relevance scoring."""
import re


def tokens(text: str) -> set[str]:
    return set(re.findall(r"[\w+#.-]+", text.casefold()))


def matching_terms(post_text: str, post_topics: list[str], interests: list[str], keywords: list[str]) -> dict[str, list[str]]:
    """Return exact matched topics and keywords so routing can explain and learn from outcomes."""
    haystack = f"{post_text} {' '.join(post_topics)}".casefold()
    words = tokens(haystack)

    def matches(term: str) -> bool:
        normalized = term.strip().casefold()
        if not normalized:
            return False
        if len(tokens(normalized)) == 1:
            return normalized in words
        return re.search(r"(?<!\w)" + re.escape(normalized) + r"(?!\w)", haystack) is not None

    return {
        "topic": sorted({term.strip() for term in interests if matches(term)}, key=str.casefold),
        "keyword": sorted({term.strip() for term in keywords if matches(term)}, key=str.casefold),
    }


def relevance_score(post_text: str, post_topics: list[str], interests: list[str], keywords: list[str]) -> int:
    """Exact interest/topic matches score 2; exact keyword matches score 1."""
    matched = matching_terms(post_text, post_topics, interests, keywords)
    return 2 * len(matched["topic"]) + len(matched["keyword"])
