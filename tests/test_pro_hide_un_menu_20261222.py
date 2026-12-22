"""レシー撮るを関係者へ先に配る間は、レシー撮るの中で UN に触れない（2026-12-22 ONLEE）。
メニューの UN 案内、ログイン前の「確定申告 × UN」、「UN は別プラン」の一文。"""
from pathlib import Path

PRO = (Path(__file__).resolve().parents[1] / "kakutei_pro.py").read_text(encoding="utf-8")


def test_switch_is_off():
    assert "SHOW_UN_IN_RESHITORU = False" in PRO
    assert 'PRO_BRAND_KICKER = "確定申告 × UN" if SHOW_UN_IN_RESHITORU else "確定申告"' in PRO


def test_menu_un_promo_behind_switch():
    i = PRO.index("        if SHOW_UN_IN_RESHITORU:\n")
    assert PRO.index('with st.container(key="pro_menu_un"):') > i
    assert PRO.index('"UN | 金持ちのキャッシュフローを開く"') > i


def test_first_screen_un_text_behind_switch():
    # 「確定申告 × UN」は切り替えの定義の中にしか残らない
    assert PRO.count("確定申告 × UN") == 2  # 説明コメントと PRO_BRAND_KICKER の定義
    assert PRO.count("{PRO_BRAND_KICKER}") == 3
    assert '("「UN | 金持ちのキャッシュフロー」は別プランです。" if SHOW_UN_IN_RESHITORU else "")' in PRO
