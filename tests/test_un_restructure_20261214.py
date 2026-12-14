"""UN画面再構成（2026-12-14 Kim指示）の回帰テスト。

記録は番号別に閉じた expander、メインの小さい説明文は
「数字の説明を見る」に集約、「守る・攻める・育てる」以下は
別メニュー「流れ」へ移し、メインの撮影ボタンは廃止。
"""
from pathlib import Path

UN = (Path(__file__).resolve().parent.parent / "un_cashflow.py").read_text(
    encoding="utf-8"
)


def test_flow_view_exists_in_nav():
    assert 'VIEW_FLOW = "流れ"' in UN
    assert '"un_bottom_flow"' in UN
    assert '"un_menu_flow"' in UN
    assert "st.columns(6)" in UN
    # 旧セッションの「流れ」をメインへ寄せる変換はもうない
    assert '_LEGACY_VIEW = {"設定": VIEW_SETTINGS}' in UN


def test_flow_section_holds_photo_band_onward():
    main = UN.index("if _section == VIEW_DASH:")
    flow = UN.index("if _section == VIEW_FLOW:")
    capture = UN.index("if _section == VIEW_CAPTURE:")
    assert main < flow < capture
    flow_body = UN[flow:capture]
    for label in ("守る・攻める・育てる", "くわしい指標を見る",
                  "月ごとの流れ・支出の質を見る", "3つの器（守る・攻める・育てる）"):
        assert label in flow_body
    assert "最近の流れ" not in flow_body
    main_body = UN[main:flow]
    for label in ('photo-band-title">守る・攻める・育てる', "最近の流れ", "くわしい指標を見る"):
        assert label not in main_body


def test_main_capture_button_removed():
    assert 'key="un_home_capture"' not in UN
    assert "撮るだけで、明細とこの数字がいっしょに整います" not in UN


def test_main_explanations_collapsed():
    assert 'st.expander("数字の説明を見る")' in UN
    main = UN.index("if _section == VIEW_DASH:")
    flow = UN.index("if _section == VIEW_FLOW:")
    main_body = UN[main:flow]
    # 説明文は expander の中だけ（カード内の decision-note は無い）
    assert 'class="decision-note">{_daily_note}' not in main_body
    assert "今日使っていいお金：{_daily_note}" in main_body


def test_record_sections_are_numbered_expanders():
    for label in (
        "1. スマート決済（PayPay・クレカ等）のスクショ読取",
        "2. 入金（売上・報酬）の記録",
        "3. 毎月決まっている収入と固定費",
        "4. スタート時の手元資金",
        "5. 過去のExcel / CSVデータを一括取り込み（移行・バックアップ用）",
    ):
        assert f'st.expander("{label}"' in UN
    assert "必要な番号を開いて記録してください" in UN
