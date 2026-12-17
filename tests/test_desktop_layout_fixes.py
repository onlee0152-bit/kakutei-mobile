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
        self.assertIn('["日付", "金額", "生活分類", "勘定科目", "取引先・内容", "区分", "メモ", "出所", "ID"]', un)
        self.assertIn('"日付", help="YYYY-MM-DD", width=80', un)
        pro = read("kakutei_pro.py")
        self.assertIn('"日付", "取引先・店名", "税込金額", "勘定科目", "支払方法"', pro)
        self.assertIn('st.column_config.SelectboxColumn(', pro)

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

    def test_un_detail_editor_dropdown_options_are_dark(self):
        # 明細表の勘定科目ドロップダウンは生成りの面に inherit の
        # 明るい文字が乗り、選択中以外がほぼ見えなかった。
        # メニュー配下の選択肢とセル編集中の入力欄を濃い文字に固定する。
        src = read("un_cashflow.py")
        self.assertIn('.click-outside-ignore [role="option"]', src)
        start = src.index('.click-outside-ignore [role="listbox"],')
        block = src[start : src.index("}", start)]
        self.assertIn("color: #221E19 !important", block)
        self.assertIn('[data-testid="stDataEditor"] input', src)

    def test_un_bottom_nav_is_opaque_with_content_clearance(self):
        # 半透明バーだとスクロール中の本文が透けて重なって見える。
        # 不透明にし、本文末尾がバーに隠れない下部余白を確保する。
        src = read("un_cashflow.py")
        start = src.index(".st-key-un_bottom_nav {")
        block = src[start : src.index("}", start)]
        self.assertIn("background: #0E1F44;", block)
        self.assertNotIn("rgba(13, 26, 38, 0.97)", src)
        self.assertIn(
            "padding-bottom: calc(110px + env(safe-area-inset-bottom)) !important",
            src,
        )

    def test_un_detail_table_widths_fit_content(self):
        # 明細表の列幅合計が本文幅（最大680px−左右余白≒640px）から
        # 行頭チェック欄を引いた幅に収まり、右端列が見切れないこと。
        import re

        src = read("un_cashflow.py")
        start = src.index('editor_key = "un_detail_editor"')
        block = src[start : src.index("edit_plan = build_transaction_plan", start)]
        widths = [int(w) for w in re.findall(r"width=(\d+)", block)]
        self.assertEqual(len(widths), 8)
        self.assertLessEqual(sum(widths), 610)

    def test_records_restore_retries_after_failure(self):
        src = read("kakutei_pro.py")
        # 失敗・0件でも同じ描画の中で読み直し、結果を状態カードに出す
        # （2026-12-14 再検収: 再読み込みで 0 件のまま固まった）。
        self.assertIn('state_key = f"records_load_state::{email}"', src)
        self.assertIn("for attempt in range(3):", src)
        self.assertNotIn("st.session_state[flag_key] = True", src)

    def test_un_radio_labels_readable_on_dark(self):
        # ラジオ選択肢（はじめの設定・有料プラン）が濃紺背景で
        # 暗い文字のまま読めなかったため、明るい文字に固定する。
        src = read("un_cashflow.py")
        self.assertIn('[data-testid="stRadio"] label p', src)
        start = src.index('[data-testid="stAppViewContainer"] [data-testid="stRadio"] label,')
        block = src[start : src.index("}", start)]
        self.assertIn("color: var(--text-main) !important", block)

    def test_un_onboarding_only_on_main_view(self):
        # はじめの設定が全タブ上部に常時出てコンテンツを押し下げていた。
        src = read("un_cashflow.py")
        self.assertIn(
            '_on_main_view = st.session_state.get("un_view") in (None, "メイン", "流れ")',
            src,
        )
        self.assertIn("if _on_main_view and needs_onboarding(", src)

    def test_un_detail_table_heading_columns_wide_enough(self):
        # 見出し「取引先・内容」・出所「レシー撮る」・メモが切れない幅。
        src = read("un_cashflow.py")
        self.assertIn('"取引先・内容", width=132', src)
        self.assertIn('"メモ": st.column_config.TextColumn("メモ", width=76)', src)
        self.assertIn('"出所": st.column_config.TextColumn("出所", width=64)', src)


if __name__ == "__main__":
    unittest.main()
