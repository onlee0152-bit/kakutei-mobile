"""デスクトップ幅テスト（2026-12-12）で見つかった表示不具合の回帰テスト。"""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


class DesktopLayoutFixesTest(unittest.TestCase):
    def test_uploader_dropzone_full_width_both_apps(self):
        # ドロップゾーン横並び flex＋nowrap span のままだと、ボタンの
        # width:100% が span 基準になり小さい左寄せボタンになる。
        for name in ("kakutei_pro.py", "un_cashflow.py"):
            src = read(name)
            self.assertIn("flex-direction: column !important", src, name)
            self.assertIn(
                'section[data-testid="stFileUploaderDropzone"] > span', src, name
            )

    def test_un_menu_toggle_specificity(self):
        # 上部バーの background 一括指定に 2本線SVGが消されない詳細度。
        src = read("un_cashflow.py")
        self.assertIn(".st-key-un_topbar .st-key-un_menu_toggle button {", src)

    def test_account_expander_open_by_default(self):
        src = read("kakutei_pro.py")
        self.assertIn('"アカウント管理・プラン変更 / ログアウト",\n            expanded=True,', src)

    def test_export_zero_records_shows_summary(self):
        src = read("kakutei_pro.py")
        self.assertIn('<span class="val">¥0</span>', src)

    def test_un_delete_button_not_truncated(self):
        src = read("un_cashflow.py")
        self.assertIn('[class*="st-key-fixed_del_"] button', src)
        self.assertIn('st.column_config.TextColumn("メモ", width=170)', src)

    def test_share_button_explicit_contrast(self):
        # iframe 内 inherit=黒文字＋半透明背景だと UN の濃色画面で読めない。
        from un_common import build_share_button
        html = build_share_button(b"abc", "a.csv", "text/csv")
        self.assertIn("color: #1c1a17; background: #ffffff;", html)
        self.assertNotIn("color: inherit", html)

    def test_table_primary_columns_first_with_pixel_widths(self):
        un = read("un_cashflow.py")
        self.assertIn('["日付", "金額", "勘定科目", "取引先・内容", "区分", "メモ", "出所", "ID"]', un)
        self.assertIn('"日付", help="YYYY-MM-DD", width=112', un)
        pro = read("kakutei_pro.py")
        self.assertIn('"日付", "税込金額", "勘定科目", "取引先・店名"', pro)
        self.assertIn('st.column_config.TextColumn("勘定科目", width=116)', pro)

    def test_un_keep_session_cookie_drawn_once(self):
        # 同じ key のコンポーネントを複数箇所で重ねると保存が競合する。
        src = read("un_cashflow.py")
        self.assertEqual(src.count("keep_session_cookie(\n"), 1)
        self.assertEqual(src.count("render_pending_deletes()"), 1)

    def test_cookie_probe_budget(self):
        # 重い画面でも Cookie 応答を待てる回数があること。
        from un_session import MAX_COOKIE_PROBES
        self.assertGreaterEqual(MAX_COOKIE_PROBES, 15)

    def test_status_card_no_duplicate_plan_row(self):
        src = read("kakutei_pro.py")
        self.assertNotIn('("プラン", plan_name)', src)
        self.assertIn('pro_section", "input") != "account"', src)

    def test_account_section_no_status_bar_or_hero(self):
        # アカウント画面は詳細ステータス行のみ。ログイン中は account 以外で
        # バッジ付きピル、未ログイン時だけヒーローを出す（重複防止）。
        src = read("kakutei_pro.py")
        self.assertIn(
            'if logged_in:\n    if st.session_state.get("pro_section", "input") != "account":',
            src,
        )
        self.assertNotIn(
            'if logged_in and st.session_state.get("pro_section", "input") != "account":',
            src,
        )

    def test_pro_account_no_duplicate_frame_name(self):
        # アカウント画面：「特別枠」はステータス行だけ。プラン欄の
        # キャプションで枠名を繰り返さない。
        src = read("kakutei_pro.py")
        self.assertIn('st.caption("Stripe決済は不要です。")', src)
        self.assertNotIn("membership_portal_note", src)

    def test_cookie_components_do_not_churn(self):
        # expires_at が毎回変わるとコンポーネント引数が変わり、応答の
        # 再実行がクリックを消す。日付単位に丸め、保持・削除の描画も
        # 値が変わった直後の数回だけにする。
        src = read("un_session.py")
        self.assertIn("def _stable_expires", src)
        self.assertNotIn("expires_at=datetime.now()", src)
        self.assertIn("KEEP_COOKIE_DRAWS = 2", src)
        self.assertIn("_un_keep_cookie_drawn", src)

    def test_records_restore_retries_after_failure(self):
        src = read("kakutei_pro.py")
        self.assertIn("attempted_at = float(st.session_state.get(flag_key) or 0)", src)
        self.assertNotIn("st.session_state[flag_key] = True", src)


if __name__ == "__main__":
    unittest.main()
