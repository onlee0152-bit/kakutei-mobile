"""レシー撮るを関係者へ先に配る間は、メニューの UN 案内を出さない（2026-12-22 ONLEE）。"""
from pathlib import Path

PRO = (Path(__file__).resolve().parents[1] / "kakutei_pro.py").read_text(encoding="utf-8")


def test_un_promo_hidden_by_switch():
    assert "SHOW_UN_PROMO_IN_MENU = False" in PRO
    i = PRO.index("        if SHOW_UN_PROMO_IN_MENU:\n")
    assert PRO.index('with st.container(key="pro_menu_un"):') > i
    assert PRO.index('"UN | 金持ちのキャッシュフローを開く"') > i
