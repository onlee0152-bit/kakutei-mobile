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
        self.assertIn('st.column_config.TextColumn("メモ", width="medium")', src)


if __name__ == "__main__":
    unittest.main()
