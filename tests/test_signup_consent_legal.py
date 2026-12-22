"""発売前必須5件（2026-12-14）の回帰テスト。

1) 規約・プライバシー同意必須 2) 案内メール事前同意（デフォルトOFF）
3) 特商法に代表者・問い合わせメール 4) シェル起動中表示
5) シェルOGP/titleがアプリ名（Streamlit表示なし）
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from un_common import (  # noqa: E402
    MARKETING_EMAIL_CONSENT_LABEL,
    TERMS_CONSENT_LABEL,
    legal_markdown,
    signup_consent_error,
    signup_consent_metadata,
)


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class SignupConsentTest(unittest.TestCase):
    def test_terms_consent_is_required(self):
        self.assertIn("必須", TERMS_CONSENT_LABEL)
        self.assertTrue(signup_consent_error(False))
        self.assertTrue(signup_consent_error(None))
        self.assertEqual("", signup_consent_error(True))

    def test_marketing_opt_in_is_optional_and_recorded(self):
        self.assertIn("任意", MARKETING_EMAIL_CONSENT_LABEL)
        meta = signup_consent_metadata(True, False, agreed_at="2026-12-14T11:38:00+09:00")
        self.assertTrue(meta["terms_agreed"])
        self.assertFalse(meta["marketing_email_opt_in"])
        self.assertIsNone(meta["marketing_email_opted_at"])
        meta2 = signup_consent_metadata(True, True, agreed_at="2026-12-14T11:38:00+09:00")
        self.assertTrue(meta2["marketing_email_opt_in"])
        self.assertEqual("2026-12-14T11:38:00+09:00", meta2["marketing_email_opted_at"])

    def test_both_apps_gate_signup_on_consent_default_off(self):
        for name in ("kakutei_pro.py", "un_cashflow.py"):
            src = _read(name)
            self.assertIn("TERMS_CONSENT_LABEL", src, name)
            self.assertIn("MARKETING_EMAIL_CONSENT_LABEL", src, name)
            self.assertIn("signup_consent_error(", src, name)
            self.assertIn("signup_consent_metadata(", src, name)
            # チェックボックスはデフォルトOFF（事前同意・必須同意とも）
            self.assertIn("value=False", src, name)
        # 旧・事後拒否の文面は残っていない
        self.assertNotIn("ご案内をお送りすることがあります", _read("kakutei_pro.py"))


class LegalDisclosureTest(unittest.TestCase):
    def test_tokushoho_has_representative_and_contact_email(self):
        for text in (legal_markdown(), _read("docs", "legal.html")):
            self.assertIn("代表者：李粲淑", text)
            self.assertIn("お問い合わせ：「レシー撮る」reshitoru@onleeone.com／「UN｜金持ちのキャッシュフロー」un@onleeone.com（メール）", text)
            self.assertNotIn("onleeone.con", text)
            self.assertIn("同意いただいた方にのみ送信", text)


class ShellPreviewAndLoadingTest(unittest.TestCase):
    def test_reshitoru_shell_ogp_and_loading(self):
        html = _read("docs", "reshitoru", "index.html")
        self.assertIn("<title>レシー撮る</title>", html)
        self.assertIn('property="og:title" content="レシー撮る"', html)
        self.assertIn("reshitoru-icon-512.png", html)
        self.assertNotIn("Streamlit", html)
        self.assertIn("skeleton", html)
        self.assertIn("起動しています…", html)
        self.assertIn('rel="preconnect" href="https://reshitoru.onrender.com"', html)

    def test_un_shell_ogp_and_loading(self):
        html = _read("docs", "index.html")
        self.assertIn('property="og:title" content="UN｜金持ちのキャッシュフロー"', html)
        self.assertIn("icons/icon-512.png", html)
        self.assertNotIn("Streamlit", html)
        self.assertIn("skeleton", html)
        self.assertIn("起動しています…", html)


if __name__ == "__main__":
    unittest.main()
