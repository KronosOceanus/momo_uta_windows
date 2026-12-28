"""版本常量和 pyproject 必须保持一致，并出现在页面标题中。"""
import json
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from momo_player.version import __version__
from momo_player.web import page

ROOT = Path(__file__).resolve().parent.parent


class TestVersion(unittest.TestCase):
    def test_version_matches_pyproject(self):
        with (ROOT / "pyproject.toml").open("rb") as stream:
            project = tomllib.load(stream)["project"]
        self.assertEqual(__version__, project["version"])

    def test_next_windows_release_version_is_170(self):
        self.assertEqual(__version__, "1.7.0")

    def test_page_shows_native_backend_hint_and_keeps_version_injection(self):
        with patch("momo_player.web.TOOLS.missing_tools", return_value=["media_backend"]):
            html = page()
        warning = json.dumps("媒体工具配置：MOMO_MEDIA_BACKEND 无效（Windows 当前仅支持 native）")
        self.assertIn(f"window.__MOMO_TOOL_WARNING = {warning};", html)
        self.assertIn(f"window.__MOMO_VERSION = {json.dumps(__version__)};", html)

    def test_page_title_contains_version(self):
        self.assertIn(f"<title>桃歌 v{__version__}</title>", page())
