"""体験画面の右上「ログイン」は新規会員登録の画面へ（2026-12-23 ONLEE）。

使い方 4/4 の「はじめる」（体験の最初の画面へ）と、上限の案内の「ログイン」（ログイン画面へ）は変えない。
"""
import ast
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
PRO = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")
TRIAL = (REPO / "components" / "pro_trial" / "index.html").read_text(encoding="utf-8")


def test_top_right_login_goes_to_signup_only():
    assert "$('toLogin').onclick = function () { emit('signup', {}); };" in TRIAL
    assert "$('limLogin').onclick = function () { emit('login', {}); };" in TRIAL
    assert '<button class="btn pri" id="toLogin">ログイン</button>' in TRIAL  # 文言は変えない
    # 「はじめる」は体験の最初の画面へ（12-18 のまま）
    assert "if (i >= LAST) { closeIntro(); if (!S.pending) show('home'); return; }" in TRIAL


def test_signup_event_opens_signup_view():
    tree = ast.parse(PRO)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_guest_trial_handle")
    state = {}

    class Stop(Exception):
        pass

    def rerun():
        raise Stop

    ns = {
        "st": type("S", (), {"session_state": state, "rerun": staticmethod(rerun)})(),
        "_guest_trial_apply_browser_reads": lambda v: None,
    }
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "k", "exec"), ns)
    try:
        ns["_guest_trial_handle"]({"id": "a1", "kind": "signup", "known": 0})
    except Stop:
        pass
    assert state["_pro_entry_view"] == "signup"


try:
    import test_app_smoke as smoke
except Exception:
    smoke = None


@unittest.skipIf(smoke is None or smoke.AppTest is None, "streamlit AppTest is not available")
class SignupFromTrialTest(smoke._AppSmokeBase if smoke else unittest.TestCase):
    def test_signup_view_after_trial_and_back_into_trial(self):
        at = self.run_app("kakutei_pro.py", {}, query_params={"trial": "1"})
        self.assertEqual([], list(at.exception))
        self.assertEqual("guest", at.session_state["_pro_entry_view"])
        # 右上の「ログイン」が送る操作と同じ結果（新規会員登録の画面）
        at.session_state["_pro_entry_view"] = "signup"
        at.run()
        self.assertEqual([], list(at.exception))
        labels = [b.label for b in at.button] + [t.label for t in at.text_input]
        self.assertTrue(any("パスワード" in l for l in labels), labels)
        self.assertIn("確認メールを送る", labels)  # 新規会員登録のフォーム
        self.assertIn("ログインへ戻る", labels)  # 会員の人はここからログインへ
