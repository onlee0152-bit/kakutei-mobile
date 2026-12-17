"""UN再検収（2026-12-14午後）の回帰テスト。"""
import pathlib

from un_common import assign_edited_record_hashes, legal_markdown

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _rec(date, store, amount, h):
    return {
        "日付": date,
        "取引先・店名": store,
        "税込金額": amount,
        "勘定科目": "消耗品費",
        "摘要・品目": "",
        "_row_hash": h,
    }


def test_delete_middle_row_keeps_other_hashes():
    prev = [
        _rec("2026-12-10", "テスト文具店", 1560, "hash-a"),
        _rec("2026-12-11", "コンビニ", 705, "hash-b"),
        _rec("2026-12-12", "カフェ", 500, "hash-c"),
    ]
    # 先頭行を削除した編集結果（行番号対応だと hash-a が残ってしまう）
    current = [
        {k: v for k, v in prev[1].items() if not k.startswith("_")},
        {k: v for k, v in prev[2].items() if not k.startswith("_")},
    ]
    assign_edited_record_hashes(prev, current)
    assert [r["_row_hash"] for r in current] == ["hash-b", "hash-c"]


def test_edited_row_pairs_with_remaining_previous():
    prev = [_rec("2026-12-10", "テスト文具店", 1560, "hash-a")]
    current = [{"日付": "2026-12-10", "取引先・店名": "テスト文具店",
                "税込金額": 1600, "勘定科目": "消耗品費", "摘要・品目": ""}]
    assign_edited_record_hashes(prev, current)
    assert current[0]["_row_hash"] == "hash-a"


def test_legal_names_gemini_country_and_terms_date():
    text = legal_markdown()
    assert "Google Gemini" in text
    assert "Google LLC" in text and "米国" in text
    assert "2026年12月14日 制定・改定" in text
    html = (ROOT / "docs" / "legal.html").read_text(encoding="utf-8")
    assert "Google Gemini" in html and "米国" in html
    assert "2026年12月14日 制定・改定" in html


def test_charts_numeric_labels_and_no_streamlit_theme():
    src = (ROOT / "un_cashflow.py").read_text(encoding="utf-8")
    assert 'pd.to_numeric(\n                _chart_df["金額"]' in src
    assert "金額ラベル" in src
    assert 'format="¥,.0f"' not in src  # ¥付きは d3 format として無効
    assert "theme=None" in src
    assert 'width="container"' in src


def test_guest_card_follows_salary_and_step4_matches():
    src = (ROOT / "un_cashflow.py").read_text(encoding="utf-8")
    # 2026-12-18：説明カードは新しい体験画面に置き換え。体験画面では手取り月給を
    # 変えると「今月貯蓄できるお金」と配分がその場で変わる。
    trial = (ROOT / "components" / "un_trial" / "index.html").read_text(encoding="utf-8")
    assert "$('#pRes').textContent=yen(sv);" in trial
    assert "bindAmt('#pTake','take');" in trial
    assert "button:disabled" in src


def test_signup_warning_once_and_reset_wording():
    src = (ROOT / "un_cashflow.py").read_text(encoding="utf-8")
    assert '_un_signup_warning' in src
    assert "この画面でログインし直し" not in src
    assert "新しいパスワードを決める画面が開きます" in src


def test_theme_file_expanded_not_passed_as_base():
    start = (ROOT / "deploy" / "start.sh").read_text(encoding="utf-8")
    assert '--theme.base "${THEME_FILE}"' not in start
    assert "tomllib" in start


def test_duplicate_receipt_not_registered_twice():
    src = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")
    assert "二重登録を避けて登録しませんでした" in src
    assert "assign_edited_record_hashes(previous, new_records)" in src
