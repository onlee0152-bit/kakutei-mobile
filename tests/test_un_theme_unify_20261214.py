from pathlib import Path
SRC = Path(__file__).resolve().parents[1].joinpath("un_cashflow.py").read_text(encoding="utf-8")

def test_flow_title_unified_with_vessels():
    assert 'photo-band-title">守る・攻める・育てる' in SRC
    assert "守る・増やす・使う" not in SRC
    assert 'st.expander("3つの器（守る・攻める・育てる）")' in SRC

def test_vessels_expander_right_below_abc_cards():
    # 4タブ化（2026-12-17）後：器カードはメイン、指標は明細、配分の入力は設定
    abc = SRC.index("器 C｜育てる")
    vessels = SRC.index('st.expander("3つの器（守る・攻める・育てる）")')
    indicators = SRC.index('st.expander("くわしい指標を見る")')
    assert abc < indicators < vessels

def test_logout_at_bottom_of_settings():
    settings = SRC.index("if _section == VIEW_SETTINGS:")
    logout = SRC.index('key="un_logout"')
    password = SRC.index('st.expander("パスワード変更")')
    assert settings < password < logout
    # ログアウトはファイル末尾付近（設定の最後）
    assert logout > len(SRC) - 1200
