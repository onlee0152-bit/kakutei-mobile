"""un_edit.py（明細の編集 → DB差分）の単体テスト。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_common import make_row_hash  # noqa: E402
from un_edit import (  # noqa: E402
    ID_COLUMN,
    apply_plan,
    build_insert_rows,
    build_transaction_plan,
    db_row_to_edit_row,
    describe_plan,
    plan_is_empty,
)

ORIGINAL = [
    {
        "id": 1,
        "row_hash": "h1",
        "tx_date": "2026-11-05",
        "flow_type": "入金",
        "partner": "テスト商事",
        "category": "事業売上",
        "cf_attribute": "入金・売上",
        "amount": 800000,
        "memo": "",
    },
    {
        "id": 2,
        "row_hash": "h2",
        "tx_date": "2026-11-08",
        "flow_type": "出金",
        "partner": "事務所家賃",
        "category": "地代家賃",
        "cf_attribute": "日々のベース",
        "amount": 120000,
        "memo": "",
    },
    {
        "id": 3,
        "row_hash": "h3",
        "tx_date": "2026-12-01",
        "flow_type": "出金",
        "partner": "文具店",
        "category": "消耗品費",
        "cf_attribute": "日々のベース",
        "amount": 30000,
        "memo": "ペン",
    },
]


def edited_rows(original=ORIGINAL):
    return [db_row_to_edit_row(row) for row in original]


class DbRowToEditRowTest(unittest.TestCase):
    def test_columns(self):
        row = db_row_to_edit_row(ORIGINAL[2])
        self.assertEqual(row[ID_COLUMN], 3)
        self.assertEqual(row["日付"], "2026-12-01")
        self.assertEqual(row["区分"], "出金")
        self.assertEqual(row["金額"], 30000)
        self.assertEqual(row["メモ"], "ペン")


class BuildPlanTest(unittest.TestCase):
    def test_no_change_is_empty(self):
        plan = build_transaction_plan(ORIGINAL, edited_rows())
        self.assertTrue(plan_is_empty(plan))
        self.assertEqual(plan["unchanged"], 3)
        self.assertEqual(describe_plan(plan), "変更はありません。")

    def test_amount_change_updates_hash_too(self):
        rows = edited_rows()
        rows[1]["金額"] = 150000
        plan = build_transaction_plan(ORIGINAL, rows)
        self.assertEqual(len(plan["updates"]), 1)
        payload = plan["updates"][0]["payload"]
        self.assertEqual(payload["amount"], 150000)
        self.assertEqual(
            payload["row_hash"],
            make_row_hash("2026-11-08", "出金", "事務所家賃", 150000),
        )
        self.assertIn("金額", plan["updates"][0]["changes"])

    def test_category_change_reclassifies_cf_attribute(self):
        rows = edited_rows()
        rows[2]["勘定科目"] = "広告宣伝費"
        plan = build_transaction_plan(ORIGINAL, rows)
        payload = plan["updates"][0]["payload"]
        self.assertEqual(payload["category"], "広告宣伝費")
        self.assertEqual(payload["cf_attribute"], "未来への投資")
        self.assertNotIn("row_hash", payload)  # 日付・取引先・金額は変わっていない

    def test_flow_type_change_is_reflected(self):
        rows = edited_rows()
        rows[2]["区分"] = "入金"
        plan = build_transaction_plan(ORIGINAL, rows)
        payload = plan["updates"][0]["payload"]
        self.assertEqual(payload["flow_type"], "入金")
        self.assertEqual(payload["cf_attribute"], "入金・売上")
        self.assertIn("row_hash", payload)

    def test_deleted_row_is_planned(self):
        rows = edited_rows()
        del rows[0]
        plan = build_transaction_plan(ORIGINAL, rows)
        self.assertEqual([item["id"] for item in plan["deletes"]], [1])
        self.assertIn("テスト商事", plan["deletes"][0]["label"])
        self.assertEqual(describe_plan(plan), "削除 1件")

    def test_added_row_is_planned(self):
        rows = edited_rows()
        rows.append(
            {
                ID_COLUMN: None,
                "日付": "2026-12-03",
                "区分": "出金",
                "取引先・内容": "カフェ",
                "勘定科目": "会議費",
                "金額": 900,
                "メモ": "打合せ",
            }
        )
        plan = build_transaction_plan(ORIGINAL, rows)
        self.assertEqual(len(plan["inserts"]), 1)
        self.assertEqual(describe_plan(plan), "追加 1件")

        insert_rows = build_insert_rows(plan, "A@Example.com")
        self.assertEqual(len(insert_rows), 1)
        row = insert_rows[0]
        self.assertEqual(row["user_email"], "a@example.com")
        self.assertEqual(row["cf_attribute"], "見直し余地")
        self.assertEqual(row["source"], "un_edit")
        self.assertEqual(
            row["row_hash"], make_row_hash("2026-12-03", "出金", "カフェ", 900)
        )

    def test_blank_added_rows_are_ignored(self):
        rows = edited_rows()
        rows.append({ID_COLUMN: None, "日付": "", "区分": "出金", "取引先・内容": "",
                     "勘定科目": "", "金額": 0, "メモ": ""})
        plan = build_transaction_plan(ORIGINAL, rows)
        self.assertEqual(plan["inserts"], [])

    def test_zero_amount_insert_is_skipped(self):
        plan = {
            "inserts": [{"日付": "2026-12-03", "区分": "出金", "取引先・内容": "x",
                         "勘定科目": "雑費", "金額": 0, "メモ": ""}]
        }
        self.assertEqual(build_insert_rows(plan, "a@example.com"), [])

    def test_deleted_row_can_stay_hidden_when_same_id_missing(self):
        # DB にしか無い行（画面から消えた行）は削除として扱う
        plan = build_transaction_plan(ORIGINAL, edited_rows()[1:])
        self.assertEqual([item["id"] for item in plan["deletes"]], [1])


class GuardTest(unittest.TestCase):
    def test_unparseable_date_keeps_original_and_warns(self):
        rows = edited_rows()
        rows[2]["日付"] = "12月1日"
        plan = build_transaction_plan(ORIGINAL, rows)
        self.assertEqual(plan["updates"], [])
        self.assertTrue(any("日付を読み取れない" in w for w in plan["warnings"]))

    def test_zero_amount_is_not_saved(self):
        rows = edited_rows()
        rows[1]["金額"] = 0
        plan = build_transaction_plan(ORIGINAL, rows)
        self.assertEqual(plan["updates"], [])
        self.assertTrue(any("金額が 0" in w for w in plan["warnings"]))


class ApplyPlanTest(unittest.TestCase):
    def test_calls_each_action(self):
        rows = edited_rows()
        rows[1]["金額"] = 150000
        del rows[0]
        rows.append({ID_COLUMN: None, "日付": "2026-12-03", "区分": "出金",
                     "取引先・内容": "カフェ", "勘定科目": "会議費", "金額": 900, "メモ": ""})
        plan = build_transaction_plan(ORIGINAL, rows)
        plan["insert_rows"] = build_insert_rows(plan, "a@example.com")

        calls = {"patch": [], "delete": [], "insert": []}
        result = apply_plan(
            plan,
            lambda row_id, payload: calls["patch"].append((row_id, payload)) or 1,
            lambda row_id: calls["delete"].append(row_id) or 1,
            lambda rows: calls["insert"].append(rows) or len(rows),
        )
        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["deleted"], 1)
        self.assertEqual(result["added"], 1)
        self.assertEqual(calls["delete"], [1])
        self.assertEqual(calls["patch"][0][0], 2)

    def test_duplicate_hash_error_is_retried_without_hash(self):
        plan = {
            "updates": [
                {
                    "id": 5,
                    "label": "2026-12-01 / 店 / ¥500",
                    "payload": {"amount": 500, "row_hash": "dup"},
                }
            ]
        }
        attempts = []

        def patch(row_id, payload):
            attempts.append(dict(payload))
            if "row_hash" in payload:
                raise RuntimeError("UN通信エラー (409): duplicate key value")
            return 1

        result = apply_plan(plan, patch, lambda row_id: 0, lambda rows: 0)
        self.assertEqual(result["updated"], 1)
        self.assertEqual(len(attempts), 2)
        self.assertNotIn("row_hash", attempts[1])
        self.assertTrue(result["failed"])  # 付け替えできなかったことは伝える

    def test_other_errors_are_reported(self):
        plan = {"deletes": [{"id": 9, "label": "2026-12-01 / 店 / ¥500"}]}
        result = apply_plan(
            plan, lambda i, p: 0, lambda i: (_ for _ in ()).throw(RuntimeError("boom")), lambda r: 0
        )
        self.assertEqual(result["deleted"], 0)
        self.assertIn("削除できませんでした", result["failed"][0])


if __name__ == "__main__":
    unittest.main()
