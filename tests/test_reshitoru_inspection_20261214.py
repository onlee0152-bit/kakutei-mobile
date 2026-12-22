"""レシー撮る検収36件（2026-12-14）の回帰テスト。"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from un_common import legal_markdown, transaction_patch_payload  # noqa: E402


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class InspectionFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pro = _read("kakutei_pro.py")
        cls.un = _read("un_cashflow.py")
        cls.billing = _read("un_billing.py")

    def test_password_minimum_eight(self):
        self.assertNotIn("6文字以上", self.pro)
        self.assertNotIn("6文字以上", self.un)
        self.assertIn("パスワード（8文字以上）", self.pro)

    def test_password_help_and_toggle_name(self):
        self.assertNotIn("次回からこのメールアドレスとパスワードで", self.pro)
        self.assertIn("利用規約・プライバシー・解約条件を表示", self.pro)
        self.assertNotIn("「利用規約・プライバシー・特商法」", self.pro)

    def test_privacy_contact_email(self):
        self.assertIn("reshitoru@onleeone.com", legal_markdown())
        self.assertIn("reshitoru@onleeone.com", _read("docs", "legal.html"))

    def test_entry_explanation_and_softened_copy(self):
        self.assertIn("撮影 → 読み取り → 出力（CSV）", self.pro)
        self.assertNotIn("レシートを撮るだけ、確定申告。", self.pro)
        self.assertNotIn("確定申告の準備が整います", self.pro)
        self.assertIn("確定申告の準備がぐっとラクに", self.pro)

    def test_sample_and_stage_names(self):
        # 体験のサンプルは実際に読み取れる形になった（2026-12-17）
        self.assertIn('"category": "消耗品費"', self.pro)
        self.assertIn('"amount": 1280', self.pro)
        self.assertNotIn("書き出す", self.pro.split("deploy")[0])
        self.assertIn('_step_label(1, "撮影")', self.pro)
        self.assertIn('_step_label(3, "出力")', self.pro)

    def test_zero_records_guidance_and_output_disabled(self):
        self.assertIn("まだレシートがありません", self.pro)
        self.assertIn("disabled=_no_records", self.pro)

    def test_keep_images_default_on_and_toggle_at_output(self):
        self.assertIn('"keep_images": True,', self.pro)
        self.assertIn("画像もZIPに同梱する（撮影前にオン）", self.pro)

    def test_status_rows_not_duplicated(self):
        self.assertIn('rows = [("今月の使用量"', self.pro)
        self.assertNotIn('("残り",', self.pro)
        self.assertIn("累計登録", self.pro)

    def test_receipt_fields_saved_and_shown(self):
        for key in ("payment_method", "invoice_no", "tax_amount", "tax_rate"):
            self.assertIn(f'"{key}"', self.pro)
        self.assertIn("登録番号（インボイス）", self.pro)
        self.assertIn("SelectboxColumn", self.pro)
        payload = transaction_patch_payload(
            {"payment_method": "現金", "invoice_no": "", "tax_amount": 0},
            {"payment_method": "振込", "invoice_no": "T123", "tax_amount": 100},
        )
        self.assertEqual(payload["payment_method"], "振込")
        self.assertEqual(payload["invoice_no"], "T123")
        self.assertEqual(payload["tax_amount"], 100)

    def test_delete_syncs_to_cloud(self):
        self.assertIn('"DELETE"', self.pro)
        self.assertIn("行を削除するとクラウド側の明細も削除されます", self.pro)

    def test_settings_email_marketing_withdrawal(self):
        self.assertIn("メールアドレス変更", self.pro)
        self.assertIn("ご案内メールの配信を停止しました", self.pro)
        self.assertIn("退会を申し込む（メール）", self.pro)

    def test_data_clear_needs_confirmation(self):
        self.assertIn("pro_clear_confirmed", self.pro)
        self.assertIn("disabled=not _clear_confirmed", self.pro)

    def test_amount_format_and_checkout_default(self):
        self.assertIn('format="¥%,d"', self.pro)
        self.assertIn('index=[plan.interval for plan in plans].index("month")', self.billing)
        self.assertIn("解約条件（期間末まで利用可）を確認しました", self.billing)

    def test_aria_labels(self):
        self.assertIn("メニューを開く・閉じる", self.pro)
        self.assertIn("出力画面へ進む", self.pro)


if __name__ == "__main__":
    unittest.main()
