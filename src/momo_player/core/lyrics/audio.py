"""读取本地音频时长。"""


def audio_duration(path) -> float:
    """本地音频时长（秒）；读不出来返回 0。"""
    try:
        from mutagen import File
        f = File(str(path))
        return float(f.info.length) if f and f.info else 0.0
    except Exception:
        # Mutagen backends raise format-specific exceptions; this helper's public
        # contract is to return 0 for every unreadable/unsupported audio file.
        return 0.0
