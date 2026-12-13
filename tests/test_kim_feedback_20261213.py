"""2026-12-13 Kim 実機フィードバック対応の回帰テスト（ソース固定）。"""
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PRO = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")
UN = (REPO / "un_cashflow.py").read_text(encoding="utf-8")
SESSION = (REPO / "un_session.py").read_text(encoding="utf-8")


class KimFeedbackTest(unittest.TestCase):
    def test_password_toggle_and_credential_store(self):
        for src in (PRO, UN):
            self.assertIn("installCredentialStore", src)
            self.assertIn("PasswordCredential", src)
            self.assertIn("data-pw-shown", src)
            self.assertIn("pointerup", src)

    def test_auth_fragment_capture(self):
        self.assertIn("def capture_auth_fragment", SESSION)
        self.assertIn("refresh_token", SESSION)
        self.assertIn("capture_auth_fragment(SESSION_COOKIE)", PRO)
        self.assertIn("capture_auth_fragment(SESSION_COOKIE)", UN)

    def test_pro_signup_confirm_field(self):
        self.assertIn("pro_free_pw2", PRO)
        self.assertIn("確認用パスワードが一致していません", PRO)

    def test_export_type_normalization(self):
        self.assertIn('df_view["要確認"]', PRO)
        self.assertIn("pd.to_numeric(df_view[_col]", PRO)

    def test_category_selectbox_all_options(self):
        self.assertIn("options=list(ACCOUNT_CATEGORIES)", PRO)
        self.assertIn("options=list(ACCOUNT_CATEGORIES)", UN)
        self.assertIn("その他入金", UN)

    def test_un_hero_score_and_copy(self):
        self.assertIn("un-hero-score-value", UN)
        self.assertIn("un_score_value=un_score", UN)
        self.assertIn("2つの余白</div>", UN)
        self.assertIn("増える余白", UN)
        self.assertIn("守れる余白", UN)
        self.assertIn("UNとは？", UN)
        self.assertIn("あなただけの安定スコアです", UN)

    def test_no_coin_display_and_no_fade(self):
        self.assertNotIn("保有 UN", UN)
        self.assertNotIn("UN紙幣の獲得履歴", UN)
        self.assertIn('[data-stale="true"]', UN)
        self.assertIn("labelAngle=0", UN)


if __name__ == "__main__":
    unittest.main()
