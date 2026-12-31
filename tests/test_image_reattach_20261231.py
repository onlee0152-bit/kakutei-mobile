"""再読み込みで消えた画像は、撮り直すと戻る（2026-12-31 ONLEE「写真がなく CSV だけ」）。"""
import unittest

from test_split_receipt import ProRegisterTest, _mixed


class ReattachTest(ProRegisterTest):
    """test_split_receipt と同じ、画面の外で _register_prepared を動かす仕掛け。"""

    def setUp(self):
        super().setUp()
        self.ns["in_android_app"] = lambda: True  # まず Android アプリの画面だけ

    def _reload(self):
        # 再読み込み：明細はクラウドから戻るが、画像と画面の記憶は消える
        for record in self.state["records"]:
            record["画像ファイル名"] = ""
        self.state["saved_images"].clear()
        self.state["processed_hashes"].clear()

    def test_reshooting_restores_the_image_without_counting(self):
        self._register(_mixed(), "a")
        self._reload()
        self.assertEqual(self._register(_mixed(), "b"), [])
        self.assertEqual(len(self.state["records"]), 2)
        self.assertEqual(self.monthly, [1])
        names = {record["画像ファイル名"] for record in self.state["records"]}
        self.assertEqual(names, set(self.state["saved_images"]))
        self.assertEqual(len(names), 1)
        self.assertTrue(self.state["_pro_reattached"])

    def test_the_web_stays_as_before(self):
        self.ns["in_android_app"] = lambda: False
        self._register(_mixed(), "a")
        self._reload()
        self.assertEqual(self._register(_mixed(), "b"), [])
        self.assertEqual(self.state["saved_images"], {})
        self.assertFalse(self.state["_pro_reattached"])

    def test_a_true_duplicate_keeps_the_first_image(self):
        self._register(_mixed(), "a")
        before = dict(self.state["saved_images"])
        self.assertEqual(self._register(_mixed(), "b"), [])
        self.assertEqual(self.state["saved_images"], before)
        self.assertFalse(self.state["_pro_reattached"])


if __name__ == "__main__":
    unittest.main()
