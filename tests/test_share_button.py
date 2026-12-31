"""un_common.build_share_button の単体テスト（外部依存なし）。

実行: python3 -m unittest discover -s tests -v
"""
import base64
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_common import SHARE_BUTTON_MAX_BYTES, build_share_button  # noqa: E402


class BuildShareButtonTest(unittest.TestCase):
    def test_android_app_downloads_zip_instead_of_sharing(self):
        # Android の Chrome は ZIP を共有できないので、アプリの画面ではダウンロードする
        self.assertIn('var downloadOnly = true && /Android/.test(', build_share_button(b"z", "a.zip", "application/zip", android_app=True))
        self.assertIn('var downloadOnly = false && /Android/.test(', build_share_button(b"z", "a.zip", "application/zip"))
        self.assertIn('var downloadOnly = false && /Android/.test(', build_share_button(b"a", "a.csv", "text/csv", android_app=True))

    def test_small_data_embeds_base64_and_filename(self):
        data = b"hello share"
        html = build_share_button(data, "report.xlsx", "application/vnd.ms-excel")
        self.assertIn(base64.b64encode(data).decode("ascii"), html)
        self.assertIn("report.xlsx", html)
        self.assertIn("navigator.canShare", html)
        self.assertIn("navigator.share", html)

    def test_over_limit_returns_empty(self):
        data = b"x" * (SHARE_BUTTON_MAX_BYTES + 1)
        self.assertEqual(build_share_button(data, "big.zip", "application/zip"), "")

    def test_exactly_at_limit_is_rendered(self):
        data = b"x" * SHARE_BUTTON_MAX_BYTES
        html = build_share_button(data, "limit.zip", "application/zip")
        self.assertIn("limit.zip", html)

    def test_empty_data_returns_empty(self):
        self.assertEqual(build_share_button(b"", "none.csv", "text/csv"), "")

    def test_custom_label_is_reflected(self):
        html = build_share_button(b"abc", "a.csv", "text/csv", label="CSVを共有")
        self.assertIn("CSVを共有", html)

    def test_default_label(self):
        html = build_share_button(b"abc", "a.csv", "text/csv")
        self.assertIn("共有・保存", html)

    def test_unsupported_collapses_iframe_frame(self):
        # canShare 非対応でボタンだけ隠すと iframe の高さが空白として
        # 残るため、枠ごと畳む JS が入っていること。
        html = build_share_button(b"abc", "a.csv", "text/csv")
        self.assertIn("window.frameElement", html)
        self.assertIn("stElementContainer", html)

    def test_desktop_fallback_downloads(self):
        # Web Share 非対応のデスクトップではダウンロードに落とす。
        # iPhone・iPad では従来どおり隠す（文書画面で戻れなくなるため）。
        html = build_share_button(b"abc", "a.csv", "text/csv")
        self.assertIn("createObjectURL", html)
        self.assertIn("a.download", html)
        self.assertIn("isIOS", html)

    def test_ids_are_unique_per_content(self):
        html_a = build_share_button(b"aaa", "a.csv", "text/csv")
        html_b = build_share_button(b"bbb", "a.csv", "text/csv")
        self.assertNotEqual(html_a, html_b)


if __name__ == "__main__":
    unittest.main()
