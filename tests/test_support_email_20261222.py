"""お問い合わせ先をアプリに入れる（2026-12-22 ONLEE）。
レシー撮る：reshitoru@onleeone.com、UN：un@onleeone.com。
メニュー・最初の画面・体験の最後のカード・規約の問い合わせ先。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _r(*p):
    return (ROOT.joinpath(*p)).read_text(encoding="utf-8")


PRO, UN = _r("kakutei_pro.py"), _r("un_cashflow.py")


def test_pro_menu_and_first_screen():
    assert 'PRO_CONTACT_EMAIL = "reshitoru@onleeone.com"' in PRO
    assert 'st.link_button("お問い合わせ", PRO_CONTACT_MAILTO, width="stretch")' in PRO
    assert PRO.index('key="pro_menu_account"') < PRO.index('key="pro_menu_contact"') < PRO.index('key="pro_menu_un"')
    i = PRO.index('st.caption(f"お問い合わせ：[{PRO_CONTACT_EMAIL}]({PRO_CONTACT_MAILTO})")')
    assert i < PRO.index('render_legal_toggle("pro_legal_entry")')


def test_un_menu_and_first_screen():
    assert 'UN_CONTACT_EMAIL = "un@onleeone.com"' in UN
    assert 'st.link_button("お問い合わせ", UN_CONTACT_MAILTO, width="stretch")' in UN
    assert UN.index('"un_menu_settings"') < UN.index('key="un_menu_contact"') < UN.index('key="un_bottom_nav"')
    i = UN.index('st.caption(f"お問い合わせ：[{UN_CONTACT_EMAIL}]({UN_CONTACT_MAILTO})")')
    assert UN.index('with st.expander("利用規約・プライバシー・解約条件"):', i) - i < 120


def test_trial_last_cards():
    pro = _r("components", "pro_trial", "index.html")
    rules = pro[pro.index("<h3>体験について</h3>"):]
    assert '<span class="addr">reshitoru@onleeone.com</span>' in rules.split("</div></div>")[0]
    un = _r("components", "un_trial", "index.html")
    r = un[un.index("const RULES="):un.index("const STEPS=")]
    assert '<span class="addr">un@onleeone.com</span>' in r and "お問い合わせ" in r
    # 部品の中から外へは移らない決まり（リンクは置かず、住所を文字で出す）
    assert "<a " not in un and "mailto:" not in un and "mailto:" not in pro


def test_legal_contact_unchanged():
    # 規約・特商法の会社の問い合わせ先は info@ のまま（2026-12-22 ONLEE）
    from un_common import legal_markdown
    for text in (legal_markdown(), _r("docs", "legal.html")):
        assert "お問い合わせ：info@onleeone.com（メール）" in text
        assert "reshitoru@onleeone.com" not in text and "un@onleeone.com" not in text
