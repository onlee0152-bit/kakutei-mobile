"""レシー撮るの入口：はじめての人には説明と体験を先に出す（2026-12-17）。

テスター指摘「アプリのことを何も知らないのに、まずアカウントを作れと
言われてもユーザーは増えない」への対応。この端末で使ったことがある人
（Cookie にメールがある・ログイン Cookie が期限切れ）には従来どおり
ログインを先に出す。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRO = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")


def _entry_src() -> str:
    start = PRO.index("def render_free_entry() -> None:")
    end = PRO.index("def init_session():")
    return PRO[start:end]


def _intro_src() -> str:
    start = PRO.index("def _render_pro_first_visit_intro() -> None:")
    end = PRO.index("def _render_pro_guest_demo() -> None:")
    return PRO[start:end]


def test_intro_has_what_steps_and_pricing():
    src = _intro_src()
    assert "レシートを撮るだけで経費データに。" in src
    for step in ("撮影", "読み取り", "出力"):
        assert f'<div class="step-title">{step}</div>' in src
    # 料金は登録画面の free-foot と同じ文言
    assert "月額 550円／年額 5,500円・税込" in src
    assert "FREE：月{FREE_MONTHLY_LIMIT}件まで" in src
    # Markdown のコードブロック化を防ぐため行頭インデントなし
    body = src[src.index('f"""<div class="pro-first-intro">') :]
    body = body[: body.index('""",')]
    assert not any(line.startswith("    <") for line in body.splitlines())


def test_newcomer_sees_intro_and_guest_before_login():
    src = _entry_src()
    newcomer = src[src.index("        else:\n            _render_pro_first_visit_intro()") :]
    i_intro = newcomer.index("_render_pro_first_visit_intro()")
    i_buttons = newcomer.index("_newcomer_buttons(primary_guest=True)")
    i_login = newcomer.index('render_member_login_form("pro_gate_login_form"')
    assert i_intro < i_buttons < i_login
    assert "登録済みの方" in newcomer


def test_guest_button_comes_before_signup_and_is_primary_for_newcomers():
    src = _entry_src()
    fn = src[src.index("def _newcomer_buttons") :]
    assert fn.index('"登録なしでまず体験する"') < fn.index("新規会員登録")
    assert 'type="primary" if primary_guest else "secondary"' in fn


def test_returning_user_keeps_login_first():
    src = _entry_src()
    ret = src[src.index("        if returning:") : src.index("        else:\n            _render_pro_first_visit_intro()")]
    assert ret.index('render_member_login_form("pro_gate_login_form"') < ret.index(
        "_newcomer_buttons(primary_guest=False)"
    )
    assert "_render_pro_first_visit_intro" not in ret


def test_returning_detection():
    start = PRO.index("def _pro_entry_is_returning")
    fn = PRO[start : PRO.index("def _render_pro_first_visit_intro")]
    assert "if saved_free_email:" in fn
    assert '("expired", "error")' in fn


def test_button_keys_unchanged_for_existing_flows():
    src = _entry_src()
    for key in ("pro_entry_open_guest", "pro_entry_open_signup"):
        assert src.count(f'key="{key}"') == 1
