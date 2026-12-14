"""UN上部余白（Kim繰り返し指摘）の回帰テスト。"""
from pathlib import Path

SRC = (Path(__file__).parent.parent / "un_cashflow.py").read_text(encoding="utf-8")


def test_main_block_container_top_padding_crushed():
    assert '[data-testid="stMainBlockContainer"]' in SRC
    assert "padding-top: 0.35rem !important" in SRC


def test_zero_height_iframe_hidden():
    assert 'iframe[height="0"]' in SRC
    assert "display: none !important" in SRC


def test_topbar_no_margin():
    assert ".st-key-un_topbar {" in SRC
    assert "margin: 0 !important" in SRC


def test_entry_brand_tight():
    assert "margin: 2px 0 2px" in SRC
    assert "margin: 18px 0 2px" not in SRC
