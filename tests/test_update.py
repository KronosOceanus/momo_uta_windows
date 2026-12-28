"""更新检查只解析固定 GitHub Release 元数据，不下载安装。"""
import json
import unittest
from unittest.mock import patch

from momo_player.service import update
from momo_player.version import __version__


def _next_patch(version: str) -> str:
    """Return a version that is guaranteed to be newer than ``version``."""
    parts = [int(part) for part in version.split(".")[:3]]
    while len(parts) < 3:
        parts.append(0)
    parts[-1] += 1
    return ".".join(str(part) for part in parts)


NEWER = _next_patch(__version__)


class Response:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()
    def __enter__(self):
        return self
    def __exit__(self, *_):
        return False
    def read(self, limit=-1):
        return self.payload[:limit] if limit >= 0 else self.payload


class TestUpdateCheck(unittest.TestCase):
    def setUp(self):
        update._CACHE.clear()
        update._CACHE.update({"at": 0.0, "data": None})

    def test_new_release_is_reported(self):
        payload = {
            "tag_name": f"v{NEWER}-win",
            "html_url": f"https://github.com/KronosOceanus/momo_uta/releases/tag/v{NEWER}",
            "body": "修复内容\n第二行",
            "published_at": "2026-12-07T00:00:00Z",
        }
        with patch.object(update.urllib.request, "urlopen", return_value=Response(payload)) as request:
            result = update.check_update(force=True)
        self.assertEqual(request.call_args.args[0].full_url,
                         "https://api.github.com/repos/KronosOceanus/momo_uta_windows/releases/latest")
        self.assertEqual(result["url"],
                         f"https://github.com/KronosOceanus/momo_uta_windows/releases/tag/v{NEWER}-win")
        self.assertTrue(result["ok"])
        self.assertTrue(result["has_update"])
        self.assertEqual((result["current"], result["latest"]), (__version__, NEWER))
        self.assertEqual(result["notes"], "修复内容\n第二行")

    def test_same_release_is_current(self):
        payload = {
            "tag_name": f"v{__version__}-win",
            "body": "",
        }
        with patch.object(update.urllib.request, "urlopen", return_value=Response(payload)):
            result = update.check_update(force=True)
        self.assertTrue(result["ok"])
        self.assertFalse(result["has_update"])

    def test_non_windows_tag_is_rejected(self):
        for tag in (f"v{NEWER}", f"v{NEWER}-win-rc1", f"v{NEWER}-win/extra"):
            with self.subTest(tag=tag), patch.object(update, "_request", return_value={"tag_name": tag}):
                self.assertFalse(update.check_update(force=True)["ok"])

    def test_network_failure_is_reported(self):
        with patch.object(update.urllib.request, "urlopen", side_effect=OSError("offline")):
            result = update.check_update(force=True)
        self.assertFalse(result["ok"])
        self.assertIn("网络", result["error"])

    def test_cached_result_is_reused_without_force(self):
        payload = {
            "tag_name": f"v{NEWER}-win",
            "html_url": f"https://github.com/KronosOceanus/momo_uta/releases/tag/v{NEWER}",
            "body": "",
        }
        with patch.object(update.urllib.request, "urlopen", return_value=Response(payload)) as request:
            first = update.check_update(force=True)
            second = update.check_update()
        self.assertEqual(first, second)
        self.assertEqual(request.call_count, 1)


if __name__ == "__main__":
    unittest.main()
