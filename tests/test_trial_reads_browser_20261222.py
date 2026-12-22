"""体験の読み取り回数をブラウザに残す（2026-12-22 ONLEE：体験はサーバーで数えず、ブラウザに記録）。

以前は Streamlit のつながりごとに数えていたため、新しいタブや再読み込みで「あと3回」に戻っていた。
画面（components/pro_trial）はブラウザに回数を残し、どの操作にも known として付けて送る。
アプリは大きい方を採り、少ない方へは戻さない。画面の動きは jsdom で別に確かめた。
"""
import ast
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PRO = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")
TRIAL = (REPO / "components" / "pro_trial" / "index.html").read_text(encoding="utf-8")


def _apply():
    tree = ast.parse(PRO)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_guest_trial_apply_browser_reads")
    state = {}
    ns = {"st": type("S", (), {"session_state": state})(), "GUEST_OWN_READ_LIMIT": 3}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "k", "exec"), ns)
    return ns["_guest_trial_apply_browser_reads"], state


def test_browser_count_raises_but_never_lowers_and_is_capped():
    apply, state = _apply()
    apply(2)
    assert state["_pro_guest_reads"] == 2
    apply(1)  # 少ない方へは戻さない
    assert state["_pro_guest_reads"] == 2
    apply(99)  # 上限より大きい値は上限まで
    assert state["_pro_guest_reads"] == 3
    for bad in (None, "", "x", -5):
        apply(bad)
    assert state["_pro_guest_reads"] == 3


def test_every_event_applies_browser_count_before_the_limit_check():
    body = PRO[PRO.index("def _guest_trial_handle(event)"):]
    body = body[: body.index("\ndef ")]
    assert body.index('_guest_trial_apply_browser_reads(event.get("known"))') < body.index('elif kind == "read":')
    assert 'if kind == "reads":' in body


def test_screen_keeps_count_in_local_storage_and_sends_it():
    assert "var READS_KEY = 'reshi-trial-reads';" in TRIAL
    assert "localStorage.setItem(READS_KEY" in TRIAL
    assert "kind: kind, known: storedReads()}" in TRIAL
    assert "function readsUsed() { var a = S.args || {}; return Math.max(a.reads || 0, storedReads()); }" in TRIAL
    assert "if (kind === 'read') storeReads(before + 1);" in TRIAL
    assert "emit('reads', {});" in TRIAL
