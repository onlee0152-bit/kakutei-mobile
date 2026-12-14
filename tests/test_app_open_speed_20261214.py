"""2026-12-14: アプリを開くのに約10秒かかる問題の回帰テスト。

原因: ログイン状態の確認で CookieManager の応答を待つとき、「まだ応答なし」と
「Cookie が 0 個」を見分けられず、Cookie が無い人（初めての人、ホーム画面シェルで
第三者 Cookie が止められる iPhone、XSRF Cookie が無くなった 12-11 以降の全員）は
MAX_COOKIE_PROBES 回（0.15 秒待ち＋描き直し）を毎回使い切っていた。
"""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class BrowserSnapshotTest(unittest.TestCase):
    def test_component_returns_cookies_with_storage(self):
        js = _read("components", "session_storage", "index.html")
        self.assertIn('args.action === "snapshot"', js)
        self.assertIn("storage: readAll(), cookies: readCookies()", js)
        self.assertIn("document.cookie", js)
        self.assertIn("decodeURIComponent", js)

    def test_read_cookies_uses_single_snapshot(self):
        src = _read("un_session.py")
        body = src.split("def read_cookies(", 1)[1].split("\ndef ", 1)[0]
        # 自前コンポーネントがあれば、その応答 1 回で決める
        self.assertIn("probe_browser_snapshot()", body)
        snap_pos = body.index("probe_browser_snapshot()")
        old_pos = body.index("wait_for_session_cookies(manager_key)")
        self.assertLess(snap_pos, old_pos)

    def test_snapshot_distinguishes_not_ready_from_empty(self):
        src = _read("un_session.py")
        body = src.split("def probe_browser_snapshot(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('_storage_call("snapshot", manager_key)', body)
        # 応答が dict なら（中身が空でも）すぐ返す
        self.assertIn("if isinstance(value, dict):", body)
        # localStorage を優先して Cookie とまとめる
        self.assertIn("merge_cookie_snapshots(", body)

    def test_both_apps_read_through_read_cookies(self):
        for name in ("kakutei_pro.py", "un_cashflow.py"):
            self.assertIn("_cookie_snapshot = read_cookies()", _read(name))


if __name__ == "__main__":
    unittest.main()
