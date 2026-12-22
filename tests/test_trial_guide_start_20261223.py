"""体験に入るたびに、使い方を 1/4 から開く（2026-12-23 ONLEE）。

入り直したのに 3/4 から開いた報告があった。画面を開いた直後は幅が決まらず、ブラウザが
別のカードに合わせ直すことがあり、以前は 1 枚目へ戻す処理が 1 回だけだった。
実際の Chrome で、3 枚目へ合わせ直されても 1/4 に戻ること、3/4 まで進めて閉じてから
入り直すと 1/4 から開くことを確かめた。
"""
import ast
import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
PRO = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")
TRIAL = (REPO / "components" / "pro_trial" / "index.html").read_text(encoding="utf-8")


def test_guide_opens_every_time_and_holds_first_card_until_touched():
    assert "reshi-intro" not in TRIAL  # 「もう見た」でとばさない
    tail = TRIAL[TRIAL.index("/* はじめ */"):]
    assert "\nopenIntro();" in tail
    assert "function openIntro() { open('oIntro'); holdFirst(); }" in TRIAL
    assert "function closeIntro() { releaseFirst(); close('oIntro'); }" in TRIAL
    for t in ("'pointerdown'", "'touchstart'", "'wheel'", "'keydown'"):
        assert t in TRIAL
    assert "$('next').onclick = function () { releaseFirst();" in TRIAL
    assert "$('skip').onclick = function () { releaseFirst();" in TRIAL


def test_reentry_count_reopens_guide_in_same_frame():
    assert "if (guideSeen !== null && args.guide !== guideSeen) openIntro();" in TRIAL
    assert 'guide=int(st.session_state.get("_pro_trial_guide_open", 0)),' in PRO


def test_trial_link_and_entry_button_bump_the_count():
    entry = PRO[PRO.index("def render_free_entry"):]
    link = entry[entry.index('if st.query_params.get("trial") == "1"'):][:400]
    assert "_pro_trial_start_guide()" in link
    button = entry[entry.index('key="pro_entry_open_guest"'):][:600]
    assert "_pro_trial_start_guide()" in button
    tree = ast.parse(PRO)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_pro_trial_start_guide")
    state = {}
    ns = {"st": type("S", (), {"session_state": state})()}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "k", "exec"), ns)
    ns["_pro_trial_start_guide"](); ns["_pro_trial_start_guide"]()
    assert state["_pro_trial_guide_open"] == 2


try:
    import test_app_smoke as smoke
except Exception:  # streamlit が無い環境
    smoke = None


@unittest.skipIf(smoke is None or smoke.AppTest is None, "streamlit AppTest is not available")
class TrialGuideAppTest(smoke._AppSmokeBase if smoke else unittest.TestCase):
    def test_trial_link_opens_guide_once_per_entry(self):
        at = self.run_app("kakutei_pro.py", {}, query_params={"trial": "1"})
        self.assertEqual([], list(at.exception))
        self.assertEqual(1, at.session_state["_pro_trial_guide_open"])

    def test_entry_button_bumps_each_time(self):
        at = self.run_app("kakutei_pro.py", {})
        self.assertEqual([], list(at.exception))
        btn = [b for b in at.button if b.label == "登録なしでまず体験する"]
        if not btn:
            self.skipTest("入口に体験ボタンが出ていない（この端末で使ったことがある人の画面）")
        btn[0].click().run()
        self.assertEqual(1, at.session_state["_pro_trial_guide_open"])
        at.session_state["_pro_entry_view"] = "login"
        at.run()
        [b for b in at.button if b.label == "登録なしでまず体験する"][0].click().run()
        self.assertEqual(2, at.session_state["_pro_trial_guide_open"])
        self.assertEqual("guest", at.session_state["_pro_entry_view"])

    def test_logged_in_with_trial_link_shows_main_app(self):
        at = self.run_app("kakutei_pro.py", {**smoke.CONFIRMED_FREE_PRO_SESSION}, query_params={"trial": "1"})
        self.assertEqual([], list(at.exception))
        plain = self.run_app("kakutei_pro.py", {**smoke.CONFIRMED_FREE_PRO_SESSION})
        # ログイン中は ?trial=1 があっても同じ画面のまま、体験には入らない
        self.assertEqual([b.label for b in plain.button], [b.label for b in at.button])
        self.assertNotIn("_pro_trial_guide_open", at.session_state)
