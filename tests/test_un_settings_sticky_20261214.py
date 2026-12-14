"""UN設定の間隔統一と上部バー固定（2026-12-14 Kim指示）の回帰テスト。

sticky は Streamlit のラッパー構造で効かずスクロールで消えたため、
両アプリとも position: fixed + 本文上余白で固定する。
"""
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
UN = (ROOT / "un_cashflow.py").read_text(encoding="utf-8")
PRO = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")


def _rule(src: str, selector: str) -> str:
    m = re.search(re.escape(selector) + r" \{([^}]*)\}", src)
    assert m, selector
    return m.group(1)


def test_un_topbar_is_fixed_with_body_top_padding():
    block = _rule(UN, ".st-key-un_topbar")
    assert "position: fixed !important" in block
    assert "position: sticky" not in block
    assert "top: 0" in block
    assert "height: 48px" in block
    assert "max-width: 680px" in block
    assert "background: var(--bg-main) !important" in block
    # 本文がバーに隠れないよう、バーがある画面だけ上余白48px
    assert ".block-container:has(.st-key-un_topbar)" in UN
    assert "padding-top: 48px !important" in UN
    # 親ラッパーは高さ0（display:none は固定した子まで消えるので不可）
    assert '[data-testid="stLayoutWrapper"]:has(> .st-key-un_topbar)' in UN


def test_pro_topbar_is_fixed_with_body_top_padding():
    block = _rule(PRO, ".st-key-pro_topbar")
    assert "position: fixed !important" in block
    assert "position: sticky" not in block
    assert "top: 0" in block
    assert "height: 54px" in block
    assert "max-width: 680px" in block
    assert "background: #F7F4EE !important" in block
    assert ".block-container:has(.st-key-pro_topbar)" in PRO
    assert "padding-top: 54px !important" in PRO
    assert '[data-testid="stLayoutWrapper"]:has(> .st-key-pro_topbar)' in PRO
    # 後段の relative 指定で固定が上書きされていないこと
    assert ".st-key-pro_topbar {\n        position: relative" not in PRO


def test_topbars_stay_above_drawers():
    # バーがドロワー・幕より手前でないと、開閉・招待タップが効かない
    for src, bar, drawer in (
        (UN, ".st-key-un_topbar", ".st-key-un_menu"),
        (PRO, ".st-key-pro_topbar", ".st-key-pro_menu"),
    ):
        bar_z = int(re.search(r"z-index:\s*(\d+)", _rule(src, bar)).group(1))
        drawer_z = int(re.search(r"z-index:\s*(\d+)", _rule(src, drawer)).group(1))
        assert bar_z > drawer_z


def test_settings_items_share_one_gap():
    # 設定全体が1コンテナに入り、直下要素の下マージン12pxだけで間隔が決まる
    # （gap合算でステージ→パスワード変更だけ2-3pxになっていたため gap は0）
    assert 'with st.container(key="un_settings_stack"):' in UN
    assert "gap: 0 !important" in UN
    assert "margin-bottom: 12px !important" in UN
    # expander のレイアウトラッパーも含め直下全要素が対象
    assert '.st-key-un_settings_stack > [data-testid="stVerticalBlock"] > *' in UN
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
