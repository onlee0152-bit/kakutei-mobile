"""ログイン直後に画面が数回ちらつく問題（2026-12-21 ONLEE）の回帰テスト。

原因: ログイン後に Cookie を保つ部品（CookieManager の読み取り・書き込み、
localStorage 書き込み）が描かれ、それぞれが値を返すたびに Streamlit が
画面全体を描き直していた。自前の部品 1 つで Cookie と localStorage を
まとめて書き、値は返さないようにした。
"""
import os
import re
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class StorageComponentWriteTest(unittest.TestCase):
    def setUp(self):
        self.js = _read("components", "session_storage", "index.html")

    def _write_branch(self):
        return self.js.split('if (args.action === "write") {', 1)[1].split(
            '} else if (args.action === "delete")', 1
        )[0]

    def test_write_returns_no_value(self):
        # 値を返すと描き直しが起きるので、書き込みでは返さない
        self.assertNotIn("setValue(", self._write_branch())
        self.assertIn('if (args.action !== "write") setValue(', self.js)

    def test_write_also_sets_cookie(self):
        self.assertIn("writeCookies(args.cookies || {});", self._write_branch())
        body = self.js.split("function writeCookies(", 1)[1].split("\n  }\n", 1)[0]
        for part in ('"Path="', '"Max-Age="', '"Expires="', '"SameSite=None"', '"Secure"'):
            self.assertIn(part, body)
        self.assertIn("encodeURIComponent", body)
        self.assertIn("document.cookie = parts.join", body)

    def test_reads_still_return_values(self):
        self.assertIn('setValue({ storage: readAll(), cookies: readCookies() });', self.js)
        self.assertIn("setValue(readAll());", self.js)


class WriteCookieValueTest(unittest.TestCase):
    def _module(self):
        try:
            import un_session  # noqa: F401
        except Exception as exc:  # streamlit が無い環境
            self.skipTest(f"un_session を読めない: {exc}")
        return un_session

    def test_uses_own_component_not_cookie_manager(self):
        un_session = self._module()
        calls = []

        def fake_component(**kwargs):
            calls.append(kwargs)
            return None

        fake_st = types.SimpleNamespace(session_state={})
        with mock.patch.object(un_session, "st", fake_st), mock.patch.object(
            un_session, "_storage_component", return_value=fake_component
        ), mock.patch.object(
            un_session, "_manager", side_effect=AssertionError("CookieManager を描かない")
        ), mock.patch.object(un_session, "_script_run_id", return_value="run1"):
            ok = un_session.keep_session_cookie("un_login", "a@example.com", "rt1")
        self.assertTrue(ok)
        self.assertEqual(1, len(calls))
        call = calls[0]
        self.assertEqual("write", call["action"])
        value = un_session.encode_session("a@example.com", "rt1")
        self.assertEqual({"un_login": value}, call["entries"])
        cookie = call["cookies"]["un_login"]
        self.assertEqual(value, cookie["value"])
        self.assertEqual("/", cookie["path"])
        self.assertEqual(un_session.COOKIE_MAX_AGE_DAYS * 86400, cookie["max_age"])
        # 同じ日のうちは引数が変わらない（部品が作り直されない）
        self.assertTrue(re.match(r"\d{4}-\d\d-\d\dT00:00:00$", cookie["expires"]))

    def test_falls_back_to_cookie_manager_without_component(self):
        un_session = self._module()
        manager = mock.Mock()
        fake_st = types.SimpleNamespace(session_state={})
        with mock.patch.object(un_session, "st", fake_st), mock.patch.object(
            un_session, "_storage_component", return_value=None
        ), mock.patch.object(un_session, "_manager", return_value=manager), mock.patch.object(
            un_session, "_script_run_id", return_value="run1"
        ):
            ok = un_session.write_text_cookie("pro_free", "a@example.com")
        self.assertTrue(ok)
        manager.set.assert_called_once()


class HiddenComponentCssTest(unittest.TestCase):
    def test_both_apps_hide_storage_component_while_loading(self):
        for name in ("un_cashflow.py", "kakutei_pro.py"):
            src = _read(name)
            self.assertIn(
                '[data-testid="stElementContainer"]:has(iframe[title$="un_session_storage"])',
                src,
                name,
            )
            self.assertIn(
                '[data-testid="stElementContainer"]:has(iframe[src*="un_session_storage"])',
                src,
                name,
            )


if __name__ == "__main__":
    unittest.main()
