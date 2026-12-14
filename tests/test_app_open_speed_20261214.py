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


class RecordsReloadOnOpenTest(unittest.TestCase):
    """再読み込みで「0 / 150件」のまま、出力も押せない（2026-12-14 再検収 2回目）。"""

    def test_reload_retries_inline_and_across_runs(self):
        src = _read("kakutei_pro.py")
        body = src.split("def ensure_records_loaded(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("for attempt in range(3):", body)
        self.assertIn('"attempts": attempts + 1', body)
        self.assertIn("RECORDS_AUTO_ATTEMPTS", body)
        # 1回目が空・失敗でも 60 秒待たずに読み直す（旧: attempted_at で 60 秒止めた）
        self.assertNotIn("attempted_at", body)
        # データクリア後は勝手に戻さない
        self.assertIn('state.get("result") == "loaded"', body)

    def test_manual_reload_button_kept(self):
        src = _read("kakutei_pro.py")
        self.assertIn("クラウドの明細を読み込み直す", src)
        self.assertIn("ensure_records_loaded(force=True)", src)


class PaymentMethodNoneTest(unittest.TestCase):
    """旧データの支払方法が表で灰色の「None」と出る（選択列は空文字を値なしで描く）。"""

    def test_blank_payment_shown_as_unset_and_saved_blank(self):
        src = _read("kakutei_pro.py")
        self.assertIn('PAYMENT_UNSET_LABEL = "未選択"', src)
        self.assertIn("clean_text(v) or PAYMENT_UNSET_LABEL", src)
        # 選択肢に空文字を入れない（空文字は「None」表示になる）
        self.assertNotIn('options=["", "現金"', src)
        # 保存前に空へ戻す
        self.assertIn('if clean_text(_rec.get("支払方法")) == PAYMENT_UNSET_LABEL:', src)
