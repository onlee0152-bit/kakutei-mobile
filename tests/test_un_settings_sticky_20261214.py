"""UN設定の間隔統一と上部バー固定（2026-12-14 Kim指示）の回帰テスト。"""
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
UN = (ROOT / "un_cashflow.py").read_text(encoding="utf-8")
PRO = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")


def _rule(src: str, selector: str) -> str:
    m = re.search(re.escape(selector) + r" \{([^}]*)\}", src)
    assert m, selector
    return m.group(1)


def test_un_topbar_is_sticky_with_opaque_background():
    block = _rule(UN, ".st-key-un_topbar")
    assert "position: sticky" in block
    assert "top: 0" in block
    assert "background: var(--bg-main) !important" in block
    # 本文の左右余白ぶん横へ広げ、スクロール中の本文を脇から透けさせない
    assert "margin: 0 -1.25rem !important" in block
    assert "margin-inline: -0.75rem !important" in UN  # スマホ幅


def test_pro_topbar_is_sticky_with_opaque_background():
    block = _rule(PRO, ".st-key-pro_topbar")
    assert "position: sticky" in block
    assert "top: 0" in block
    assert "background: #F7F4EE !important" in block
    assert "margin: 0 -1.25rem !important" in block
    # 後段の relative 指定で sticky が上書きされていないこと
    assert ".st-key-pro_topbar {\n        position: relative" not in PRO


def test_topbars_stay_above_drawers():
    for src, bar, drawer in (
        (UN, ".st-key-un_topbar", ".st-key-un_menu"),
        (PRO, ".st-key-pro_topbar", ".st-key-pro_menu"),
    ):
        bar_z = int(re.search(r"z-index:\s*(\d+)", _rule(src, bar)).group(1))
        drawer_z = int(re.search(r"z-index:\s*(\d+)", _rule(src, drawer)).group(1))
        assert bar_z > drawer_z


def test_settings_items_share_one_gap():
    # 設定全体が1コンテナに入り、直下の gap だけで間隔が決まる
    assert 'with st.container(key="un_settings_stack"):' in UN
    block = _rule(UN, '.st-key-un_settings_stack > [data-testid="stVerticalBlock"]')
    assert "gap: 10px !important" in block
    # 個別マージン（ステージ帯・見出し・アカウント行）は打ち消す
    assert ".st-key-un_settings_stack .balance-strip" in UN
    assert ".st-key-un_settings_stack .account-line" in UN


def test_settings_big_divider_removed():
    # 利用規約とご契約の間の大きな空白の原因だった区切り線を出さない
    assert 'class="footer-divider"' not in UN


def test_settings_item_order_unchanged():
    settings = UN.split('key="un_settings_stack"', 1)[1]
    order = [
        settings.index("現在のステージ"),
        settings.index('st.expander("パスワード変更")'),
        settings.index('st.expander("利用規約・プライバシー・解約条件")'),
        settings.index('st.expander("ご契約・お支払い情報の確認")'),
        settings.index('st.button("ログアウト"'),
    ]
    assert order == sorted(order)
