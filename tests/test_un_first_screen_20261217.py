"""UN の入口：はじめての人には説明と体験を先に出す（2026-12-17）。

テスター指摘「アプリのことを何も知らないのに、まずアカウントを作れと
言われてもユーザーは増えない」への対応（レシー撮ると同じ）。この端末で
使ったことがある人には従来どおりログインを先に出す。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UN = (ROOT / "un_cashflow.py").read_text(encoding="utf-8")


def _fn(name: str, next_name: str) -> str:
    return UN[UN.index(f"def {name}") : UN.index(f"def {next_name}")]


def _entry_src() -> str:
    start = UN.index("if not st.session_state[\"user_email\"] or not st.session_state[\"access_token\"]:\n    # はじめての人")
    return UN[start : UN.index('with st.expander("パスワードを忘れた方")', start)]


def test_intro_has_what_and_pricing_from_upgrade_gate():
    src = _fn("_render_un_first_visit_intro", "_un_newcomer_buttons")
    assert "「今月貯蓄できるお金」を先に決めるアプリです。" in src
    for word in ("記録する", "確認する", "整える"):
        assert f"<strong>{word}</strong>" in src
    price = "月額880円／年額8,800円（税込）・最初の1ヶ月無料"
    assert price in src
    # メンバーシップ案内と同じ文言
    gate = UN[UN.index("def render_upgrade_gate") :]
    assert price in gate[: gate.index("\ndef ", 1)]
    body = src[src.index('"""<div class="un-first-intro">') :]
    body = body[: body.index('</div>""",')]
    assert not any(line.startswith(" ") for line in body.splitlines())


def test_newcomer_sees_intro_and_guest_before_login():
    src = _entry_src()
    i_intro = src.index("_render_un_first_visit_intro()")
    i_buttons = src.index("_un_newcomer_buttons(primary_guest=True)")
    i_divider = src.index("登録済みの方")
    i_login = src.index('st.form("login_form")')
    assert i_intro < i_buttons < i_divider < i_login
    assert "if not _un_returning:" in src[:i_intro]


def test_returning_user_keeps_login_first():
    src = _entry_src()
    i_login = src.index('st.form("login_form")')
    i_ret = src.index('elif _un_entry_view != "guest" and _un_returning:')
    assert i_login < i_ret
    assert "_un_newcomer_buttons(primary_guest=False)" in src[i_ret:]


def test_guest_button_first_and_keys_kept():
    fn = _fn("_un_newcomer_buttons", "_render_un_guest_demo")
    assert fn.index('"登録なしでまず体験する"') < fn.index('"新規会員登録"')
    assert 'key="un_entry_open_guest"' in fn and 'key="un_entry_open_signup"' in fn
    assert 'type="primary" if primary_guest else "secondary"' in fn


def test_returning_detection():
    fn = _fn("_un_entry_is_returning", "_render_un_first_visit_intro")
    for sig in ("_un_onboarding_done", "_un_login_note", 'verified") == "1"', "_un_login_warning", "_un_login_error"):
        assert sig in fn
