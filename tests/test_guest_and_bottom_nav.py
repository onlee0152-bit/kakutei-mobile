from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
UN = (ROOT / "un_cashflow.py").read_text(encoding="utf-8")
PRO = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")
COMMON = (ROOT / "un_common.py").read_text(encoding="utf-8")

def test_un_bottom_nav_coexists_with_drawer():
    assert 'key="un_bottom_nav"' in UN
    assert 'key="un_menu"' in UN  # drawer remains
    for key in ("un_bottom_dash","un_bottom_record","un_bottom_detail","un_bottom_settings"):
        assert key in UN

def test_un_nav_and_login_use_callbacks():
    # 本文でボタンの戻り値を受けると、コンポーネント応答の再実行が
    # 割り込んだときにクリックが1回分消える（下部タブ・ログインで発生）。
    # 遷移とログイン送信はコールバックで確定させる。
    assert UN.count("on_click=_un_nav_to") == 2  # ドロワー＋下部タブ
    assert "on_click=_un_toggle_menu" in UN
    assert "on_click=_handle_un_login_submit" in UN
    assert "login_submitted" not in UN


def test_guest_demo_both_apps_no_save():
    assert "_render_un_guest_demo" in UN and "登録なしでまず体験する" in UN
    assert "_render_pro_guest_demo" in PRO and "登録なしでまず体験する" in PRO
    assert "保存されません" in UN and "保存はされません" in PRO
    assert "_pro_guest_clicks" in PRO
    # UN の体験は記録をブラウザの中だけに置き、アプリへは何も保存しない（2026-12-18）
    assert "サーバー・実データには何も送らない" in UN

def test_confirmation_mail_guidance():
    assert "迷惑メールフォルダ" in COMMON
    assert "既に登録済み" in COMMON
    assert "迷惑メールフォルダと送信先アドレスをご確認ください" in PRO

def test_un_hero_html_not_indented_code_block():
    assert '\n<div class="un-hero">' in UN
    assert '\n    <div class="un-hero">' not in UN

def test_confirmation_redirect_defaults_per_app():
    assert 'DEFAULT_PRO_APP_URL = "https://reshitoru.onrender.com"' in PRO
    assert "un-cashflow.onrender.com" in UN
    assert "kakutei-mobile-wrhkedq9ttn5xzfwvfubm3" not in PRO
    assert "kakutei-mobile-wrhkedq9ttn5xzfwvfubm3" not in UN

def test_password_eye_and_hint_css():
    assert "InputInstructions" in COMMON
    assert "Material Symbols" in COMMON
