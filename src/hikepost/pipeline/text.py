import re
import unicodedata


def display_title(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    compact = re.sub(r"[\s_-]+", " ", normalized).strip()
    safe = "".join(character for character in compact if character.isprintable())
    return safe[:80] or "Untitled hike"
