"""2026-12-14 夕方の残り修正（レシー撮る・UN 再検収）の回帰テスト。"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from un_common import page_language_script  # noqa: E402
from un_receipt import inclusive_tax_amount, normalize_receipt  # noqa: E402


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class TaxAmountTest(unittest.TestCase):
    def test_inclusive_tax_is_floored(self):
        # ¥1,560（10%）は 141.8… → ¥141（四捨五入の ¥142 にしない）
        self.assertEqual(inclusive_tax_amount(1560, 10), 141)
        self.assertEqual(inclusive_tax_amount(1080, 8), 80)
        self.assertEqual(inclusive_tax_amount(1000, 0), 0)
        self.assertEqual(inclusive_tax_amount(0, 10), 0)
        self.assertEqual(inclusive_tax_amount("¥1,100", 10), 100)

    def test_receipt_value_wins_and_missing_is_computed(self):
        base = {"date": "2026-12-10", "store": "テスト文具店", "amount": 1560,
                "category": "消耗品費", "tax_rate": 10}
        self.assertEqual(normalize_receipt({**base, "tax_amount": 141})["tax_amount"], 141)
        self.assertEqual(normalize_receipt({**base, "tax_amount": 0})["tax_amount"], 141)
        self.assertEqual(normalize_receipt(base)["tax_amount"], 141)

    def test_cloud_fallback_uses_floor(self):
        src = _read("kakutei_pro.py")
        self.assertNotIn("* 10 / 110", src)
        self.assertIn("inclusive_tax_amount(r.get(\"amount\"), _rate)", src)


class PaymentMethodNoneTest(unittest.TestCase):
    def test_loaded_rows_clean_none_strings(self):
        src = _read("kakutei_pro.py")
        self.assertIn('"支払方法": clean_text(r.get("payment_method")),', src)
        self.assertNotIn('str(r.get("payment_method") or "")', src)
        self.assertIn('for _col in ("支払方法", "インボイス番号"):', src)


class RecordsReloadTest(unittest.TestCase):
    def test_reload_button_and_error_message(self):
        src = _read("kakutei_pro.py")
        self.assertIn("クラウドの明細を読み込み直す", src)
        self.assertIn("ensure_records_loaded(force=True)", src)
        self.assertIn("クラウドの明細を読み込めませんでした", src)


class PageLanguageTest(unittest.TestCase):
    def test_script_sets_lang_and_hides_icon_names(self):
        js = page_language_script()
        self.assertIn('doc.documentElement.lang = "ja"', js)
        self.assertIn('stIconMaterial', js)
        self.assertIn("本文へスキップ", js)

    def test_both_apps_inject_script(self):
        for name in ("kakutei_pro.py", "un_cashflow.py"):
            self.assertIn("components.html(page_language_script(), height=0)", _read(name))


class PasswordRecoveryTest(unittest.TestCase):
    def test_fragment_routes_recovery_to_reset_screen(self):
        src = _read("un_session.py")
        self.assertIn('params.get("type") === "recovery"', src)
        self.assertIn('"?reset=1"', src)
        self.assertIn("def render_recovery_password_form(", src)

    def test_apps_show_recovery_form_and_new_wording(self):
        pro = _read("kakutei_pro.py")
        un = _read("un_cashflow.py")
        self.assertIn("render_recovery_password_form(\n    un_change_password,", pro)
        self.assertIn("render_recovery_password_form(\n    sb_change_password,", un)
        self.assertIn("新しいパスワードを決める画面が開きます", pro)
        self.assertNotIn("「パスワード変更」から新しいパスワードに変えてください", pro)
        # ログイン欄のメールアドレスがあれば2つ目のメール欄を出さない
        self.assertIn("別のアドレスに送る", pro)


class NamingTest(unittest.TestCase):
    def test_home_and_step_names_match_signup(self):
        src = _read("kakutei_pro.py")
        self.assertNotIn("メイン登録", src)
        self.assertIn('st.button("ホーム", key="pro_back_to_input"', src)
        self.assertIn('_step_label(2, "読み取り")', src)
        self.assertNotIn('_step_label(2, "状態")', src)

    def test_entry_has_one_line_lead(self):
        src = _read("kakutei_pro.py")
        self.assertIn('class="pro-entry-lead"', src)


if __name__ == "__main__":
    unittest.main()
