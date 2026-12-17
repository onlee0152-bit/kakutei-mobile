"""UN画面再構成（2026-12-14 Kim指示）の回帰テスト。

記録は番号別に閉じた expander、メインの小さい説明文は
「数字の説明を見る」に集約、メインの撮影ボタンは廃止。
2026-12-17 の4タブ化で、旧「流れ」の上半分（守る・攻める・育てる）は
メインの下、下半分（くわしい指標・月ごとの流れ）は明細の上に移した。
"""
from pathlib import Path

UN = (Path(__file__).resolve().parent.parent / "un_cashflow.py").read_text(
    encoding="utf-8"
)

MAIN_CONT = "# メイン（続き）：3つの器・アップグレード案内・育てる器の未来"
DETAIL_HEAD = "# 明細（前半）：月ごとの流れ（旧「流れ」の下半分）"


def test_four_tabs_in_nav():
    assert 'VIEW_FLOW = "流れ"' not in UN
    assert 'VIEW_RECORD = "記録"' in UN
    assert '"un_bottom_flow"' not in UN
    assert '"un_menu_flow"' not in UN
    assert "st.columns(4)" in UN
    # 旧セッションの「流れ」はメインへ寄せる
    assert '"流れ": VIEW_DASH,' in UN


def test_old_flow_content_is_split_between_main_and_detail():
    main = UN.index("if _section == VIEW_DASH:")
    cont = UN.index(MAIN_CONT)
    detail = UN.index(DETAIL_HEAD)
    capture = UN.index("if _section == VIEW_RECORD and _record_mode == REC_CAPTURE:")
    assert main < cont < detail < capture
    cont_body = UN[cont:detail]
    for label in ("守る・攻める・育てる", "器 A｜守り", 'st.expander("育てる器の未来を見る")'):
        assert label in cont_body
    detail_body = UN[detail:capture]
    for label in ("くわしい指標を見る", "月ごとの流れ・支出の質を見る"):
        assert label in detail_body
    assert "最近の流れ" not in cont_body
    main_body = UN[main:cont]
    for label in ('photo-band-title">守る・攻める・育てる', "最近の流れ", "くわしい指標を見る"):
        assert label not in main_body


def test_main_capture_button_removed():
    assert 'key="un_home_capture"' not in UN
    assert "撮るだけで、明細とこの数字がいっしょに整います" not in UN


def test_main_explanations_collapsed():
    assert 'st.expander("数字の説明を見る")' in UN
    main = UN.index("if _section == VIEW_DASH:")
    cont = UN.index(MAIN_CONT)
    main_body = UN[main:cont]
    # 説明文は expander の中だけ（カード内の decision-note は無い）
    assert 'class="decision-note">{_daily_note}' not in main_body
    assert "今日使っていいお金：{_daily_note}" in main_body


def test_record_sections_are_numbered_expanders():
    assert 'st.expander("スマート決済（PayPay・クレカ等）のスクショ読取"' in UN
    for label in (
        "1. 入金（売上・報酬）の記録",
        "2. 毎月決まっている収入と固定費",
        "3. スタート時の手元資金",
        "4. 過去のExcel / CSVデータを一括取り込み（移行・バックアップ用）",
    ):
        assert f'st.expander("{label}"' in UN
    assert "必要な番号を開いて記録してください" in UN
