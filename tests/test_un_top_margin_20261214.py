"""UN上部余白（Kim繰り返し指摘）の回帰テスト。"""
from pathlib import Path

SRC = (Path(__file__).parent.parent / "un_cashflow.py").read_text(encoding="utf-8")


def test_main_block_container_top_padding_crushed():
    assert '[data-testid="stMainBlockContainer"]' in SRC
    assert "padding-top: 0 !important" in SRC
    assert "padding-top: 0.35rem" not in SRC
    assert "@media (max-width: 640px)" in SRC


def test_zero_height_iframe_hidden():
    assert 'iframe[height="0"]' in SRC
    assert "display: none !important" in SRC


def test_topbar_no_margin():
    # 2026-12-14: sticky は効かなかったため position: fixed で固定。
    # 上下マージンは0、左右は中央寄せ（margin: 0 auto）。
    assert ".st-key-un_topbar {" in SRC
    topbar = SRC.split(".st-key-un_topbar {", 1)[1].split("}", 1)[0]
    assert "margin: 0 auto !important" in topbar
    assert "position: fixed !important" in topbar


def test_entry_brand_tight():
    assert "line-height: 1.05" in SRC
    assert "margin: 18px 0 2px" not in SRC


def test_header_toolbar_zero_height():
    assert '[data-testid="stHeader"]' in SRC
    assert "max-height: 0 !important" in SRC


def test_topbar_height_compact():
    # Kim実機指摘: 上部バー自体が高い。ボタン36px・上下padding 0。
    assert "height: 36px !important" in SRC
    assert "min-height: 36px !important" in SRC
    topbar = SRC.split(".st-key-un_topbar {", 1)[1].split("}", 1)[0]
    # 固定バーは上下6pxの帯だが、ボタン自体は36pxのまま
    assert "padding: 6px 1.25rem !important" in topbar
