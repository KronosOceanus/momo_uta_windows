"""Windows filename rules shared by lyric storage and export."""
import re

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DEVICE = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]|CONIN\$|CONOUT\$)(?= *\.|$)", re.I)


def safe_filename(name: str) -> str:
    name = _INVALID.sub("_", name).rstrip(" .") or "untitled"
    return _DEVICE.sub(r"\1_", name, count=1)
