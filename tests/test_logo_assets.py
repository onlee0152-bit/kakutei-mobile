"""レシー撮る メインロゴ（縦型／横型）の配置とフォールバックの確認。"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class LogoAssetsTest(unittest.TestCase):
    def test_logo_files_exist_and_are_transparent_png(self):
        from PIL import Image

        for name in ("vertical", "horizontal"):
            path = ROOT / "assets" / f"reshitoru-logo-{name}.png"
            self.assertTrue(path.exists(), f"missing {path}")
            image = Image.open(path)
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.mode, "RGBA")
            # 四隅は透過（白背景が残っていない）
            self.assertEqual(image.getpixel((0, 0))[3], 0)

    def test_logo_placement_and_fallback_in_source(self):
        source = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")
        # 入口は縦型、トップバーは横型
        self.assertIn('_pro_logo_html("vertical", "pro-logo-vertical"', source)
        self.assertIn('"pro-logo-topbar"', source)
        # 画像が読めない場合の文字フォールバックが残っている
        self.assertIn("pro-topbar-brand\">レシー撮る", source)
        self.assertIn("pro-photo-title\">レシー撮る", source)


if __name__ == "__main__":
    unittest.main()
