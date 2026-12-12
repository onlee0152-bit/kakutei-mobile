"""ログイン記憶（Cookie）の符号化・失効判定のテスト。

ブラウザの Cookie 読み書き自体はコンポーネント（JS）が行うため、ここでは
Cookie に載せる文字列の作り方と、失効（もう使えない）判定だけを確かめる。
アプリ全体での復元・保存は tests/test_app_smoke.py の LoginPersistenceTest。
"""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from un_session import (
    cookie_component_suffix,
    decode_session,
    encode_session,
    is_expired_refresh_error,
    refresh_from_cookie,
)


class SessionCookieEncodingTest(unittest.TestCase):
    def test_round_trip(self):
        value = encode_session("Member@Example.com ", "abc-123.def")
        self.assertIsInstance(value, str)
        self.assertEqual(
            {"email": "member@example.com", "refresh_token": "abc-123.def"},
            decode_session(value),
        )

    def test_cookie_value_needs_no_quoting(self):
        # Cookie の値に ; , 空白 が混ざるとブラウザ側で切れる。base64url だけにしておく
        value = encode_session("member@example.com", "a;b c,d")
        self.assertTrue(re.match(r"^[A-Za-z0-9_\-=]+$", value), value)
        self.assertEqual(
            {"email": "member@example.com", "refresh_token": "a;b c,d"},
            decode_session(value),
        )

    def test_unicode_email_round_trip(self):
        value = encode_session("ユーザー@example.com", "tok")
        self.assertEqual("ユーザー@example.com", decode_session(value)["email"])

    def test_broken_values_are_ignored(self):
        for broken in (None, "", "   ", "!!!", "bm90LWpzb24", encode_session("", "tok")):
            self.assertIsNone(decode_session(broken), broken)

    def test_missing_token_is_ignored(self):
        # メールだけ・token だけの Cookie はログインとして使わない
        self.assertIsNone(decode_session(encode_session("member@example.com", "")))

    def test_names_are_separate_per_app(self):
        # UN と Pro は別ドメインなので同じ名前でも衝突しないが、取り違え防止に分けている
        for name in ("un_cashflow.py", "kakutei_pro.py"):
            source = (REPO / name).read_text(encoding="utf-8")
            self.assertIn("SESSION_COOKIE = ", source, name)


class ExpiredRefreshTest(unittest.TestCase):
    def test_supabase_invalid_refresh_is_expired(self):
        self.assertTrue(is_expired_refresh_error("Invalid Refresh Token: Refresh Token Not Found"))
        self.assertTrue(is_expired_refresh_error({"error": "invalid_grant"}))
        self.assertTrue(is_expired_refresh_error("Refresh token has expired"))
        self.assertTrue(is_expired_refresh_error("refresh_token_not_found"))
        self.assertTrue(is_expired_refresh_error("Token has been revoked"))

    def test_network_errors_are_not_treated_as_expired(self):
        # 一時的な通信エラーで Cookie を消すと、次に開いたときにもう戻せなくなる
        for message in (
            "Supabaseに接続できません: timed out",
            "timed out",
            "429 Too Many Requests",
            "503 Service Unavailable",
            "",
        ):
            self.assertFalse(is_expired_refresh_error(message), message)


class RefreshFromCookieTest(unittest.TestCase):
    def test_restored_session_keeps_user_for_email_confirmation_gate(self):
        cookies = {
            "un_login": encode_session("member@example.com", "refresh-old")
        }
        status, restored = refresh_from_cookie(
            "un_login",
            lambda refresh_token: {
                "access_token": "access-new",
                "refresh_token": "refresh-new",
                "user": {
                    "email": "member@example.com",
                    "email_confirmed_at": None,
                },
            },
            cookies=cookies,
        )
        self.assertEqual("ok", status)
        self.assertEqual("access-new", restored["access_token"])
        self.assertIsNone(restored["user"]["email_confirmed_at"])


if __name__ == "__main__":
    unittest.main()


class ShellIframePersistenceTest(unittest.TestCase):
    """ホーム画面シェル（別ドメイン iframe）でもログインが戻ること。

    シェル内では Cookie が第三者扱いで保存できないことがあるため、
    localStorage ミラーと SameSite=None; Secure が必須。
    """

    def test_storage_mirror_wins_over_stale_cookie(self):
        from un_session import merge_cookie_snapshots

        merged = merge_cookie_snapshots(
            {"pro_login": "old", "pro_free": "t:abc"},
            {"pro_login": "new"},
        )
        self.assertEqual("new", merged["pro_login"])
        self.assertEqual("t:abc", merged["pro_free"])

    def test_cookie_is_cross_site_capable(self):
        source = (REPO / "un_session.py").read_text(encoding="utf-8")
        self.assertNotIn('same_site="lax"', source)
        self.assertEqual(2, source.count('same_site="none"'))
        self.assertEqual(2, source.count("secure=True"))

    def test_storage_component_frontend_exists(self):
        index = REPO / "components" / "session_storage" / "index.html"
        html = index.read_text(encoding="utf-8")
        self.assertIn("localStorage", html)
        self.assertIn("streamlit:componentReady", html)
        self.assertIn("streamlit:setComponentValue", html)

    def test_transient_refresh_failure_does_not_clear_login(self):
        # 401 でも、一時的な通信失敗（error/none）ではログイン状態を消さない
        for name in ("kakutei_pro.py", "un_cashflow.py"):
            source = (REPO / name).read_text(encoding="utf-8")
            self.assertIn('refresh_status in ("ok", "expired")', source, name)
            self.assertIn("is_expired_refresh_error", source, name)


class CookieComponentKeyTest(unittest.TestCase):
    """1回の描画で複数Cookieを書いても key が衝突しないこと。

    登録時にプラン選択とメール記憶を続けて書くと、以前は同じ
    コンポーネント key で DuplicateWidgetID になり、確認メールは
    送られるのに確認待ち画面へ進まなかった。
    """

    def test_suffix_differs_per_cookie(self):
        self.assertNotEqual(
            cookie_component_suffix("pro_signup_plan"),
            cookie_component_suffix("pro_free_email"),
        )

    def test_suffix_differs_per_occurrence(self):
        self.assertNotEqual(
            cookie_component_suffix("pro_free_email", 0),
            cookie_component_suffix("pro_free_email", 1),
        )
