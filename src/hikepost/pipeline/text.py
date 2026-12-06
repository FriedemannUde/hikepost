import re
import unicodedata

MAX_NOTES_LENGTH = 20_000


def display_title(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    compact = re.sub(r"[\s_-]+", " ", normalized).strip()
    safe = "".join(character for character in compact if character.isprintable())
    return safe[:80] or "Unbenannte Wanderung"


def clean_notes(value: str) -> str:
    normalized = unicodedata.normalize("NFC", value).replace("\r\n", "\n").replace("\r", "\n")
    safe = "".join(
        character for character in normalized if character.isprintable() or character in "\n\t"
    ).strip()
    if len(safe) > MAX_NOTES_LENGTH:
        raise ValueError(f"Notes exceed {MAX_NOTES_LENGTH} characters")
    return safe
