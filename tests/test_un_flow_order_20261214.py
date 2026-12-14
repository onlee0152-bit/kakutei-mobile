"""UN流れ画面の並び替え（2026-12-14 Kim指示）の回帰テスト。

「流れ」表題のすぐ下に器A・B・Cカード、残りはその下。
最近の流れ（最新の支払い）は明細画面の上段。
"""
from pathlib import Path

UN = (Path(__file__).resolve().parent.parent / "un_cashflow.py").read_text(
    encoding="utf-8"
)


def _flow_body():
    flow = UN.index("if _section == VIEW_FLOW:")
    capture = UN.index("if _section == VIEW_CAPTURE:")
    return UN[flow:capture]


def test_vessel_abc_right_under_flow_title():
    body = _flow_body()
    title = body.index('photo-band-title">守る・攻める・育てる')
    a = body.index("器 A｜守り（手元現金・好機待機）")
    b = body.index("器 B｜攻め（事業・自己投資）")
    c = body.index("器 C｜育てる（長期資産・積立）")
    rest = body.index("くわしい指標を見る")
    assert title < a < b < c < rest
    # ABCカードは1組だけ（下のexpander内に重複しない）
    assert body.count("器 A｜守り") == 1
    assert body.count("器 B｜攻め") == 1
    assert body.count("器 C｜育てる") == 1


def test_vessel_inputs_share_session_keys_with_cards():
    for key in ("vessel_w_guard", "vessel_w_grow", "vessel_w_asset"):
        assert f'key="{key}"' in UN
        assert f'setdefault("{key}"' in UN


def test_recent_flow_at_top_of_detail():
    assert "def render_recent_flow():" in UN
    detail = UN.index("if _section == VIEW_DETAIL:")
    body = UN[detail:]
    title = body.index("入出金の記録一覧")
    recent = body.index("render_recent_flow()")
    editor = body.index("st.data_editor(")
    assert title < recent < editor
    # 流れ画面側にはもう無い
    assert "最近の流れ" not in _flow_body()
