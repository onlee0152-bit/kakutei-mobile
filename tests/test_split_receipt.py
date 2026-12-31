"""税率が混ざるレシートを税率ごとの行に分ける（2026-12-28 ONLEE：A案）。

- 税率ごとの税込額の合計がレシートの合計と一致するときだけ分ける。
- 分けられないときは黙ってどれかに寄せず、税率を「要確認」にする。
- 件数（無料枠・UN の付与）はレシート1枚で1件。
"""
import ast
import os
import sys
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import un_common  # noqa: E402
import un_receipt  # noqa: E402
from un_receipt import (  # noqa: E402
    MIXED_RATE_MARK,
    is_split_followup,
    receipt_prompt,
    receipt_schema,
    receipt_to_record,
    split_note,
    split_receipt,
)


def _mixed(**extra):
    parsed = {
        "date": "2027-04-02",
        "store": "スーパー",
        "category": "消耗品費",
        "amount": 2110,
        "tax_rate": 10,
        "tax_amount": 110,
        "summary": "食品・日用品",
        "tax_breakdown": [
            {"tax_rate": 1, "amount": 1010, "tax_amount": 10, "category": "会議費", "summary": "弁当"},
            {"tax_rate": 10, "amount": 1100, "tax_amount": 100, "category": "消耗品費", "summary": "洗剤"},
        ],
    }
    parsed.update(extra)
    return parsed


class SplitTest(unittest.TestCase):
    def test_each_rate_becomes_its_own_row(self):
        records = [receipt_to_record(p) for p in split_receipt(_mixed())]
        self.assertEqual(
            [(r["税率(%)"], r["税込金額"], r["消費税額"], r["勘定科目"]) for r in records],
            [(10, 1100, 100, "消耗品費"), (1, 1010, 10, "会議費")],
        )
        self.assertEqual(records[0]["摘要・品目"], "洗剤［税率分割 1/2］")
        self.assertEqual(
            [is_split_followup(r["摘要・品目"]) for r in records], [False, True]
        )
        self.assertIn("10% ¥1,100 ・ 1%（軽減） ¥1,010", split_note(records))

    def test_three_rates_and_missing_tax_amount(self):
        parsed = _mixed(amount=3190)
        parsed["tax_breakdown"].append({"tax_rate": 8, "amount": 1080, "tax_amount": 0})
        parts = split_receipt(parsed)
        self.assertEqual([p["tax_rate"] for p in parts], [10, 8, 1])
        self.assertEqual(receipt_to_record(parts[1])["消費税額"], 80)

    def test_single_rate_is_unchanged(self):
        for breakdown in (
            [],
            None,
            [{"tax_rate": 10, "amount": 2110, "tax_amount": 191}],
            [{"tax_rate": 10, "amount": 2110, "tax_amount": 191},
             {"tax_rate": 8, "amount": 0, "tax_amount": 0}],
        ):
            parsed = _mixed(tax_breakdown=breakdown)
            self.assertEqual(split_receipt(parsed), [parsed])

    def test_unreadable_mix_needs_confirmation(self):
        bad = (
            _mixed(amount=2200),  # 合計が合わない
            _mixed(tax_breakdown=[{"tax_rate": 10, "amount": 1100}, {"tax_rate": 8, "amount": 0}]),
            _mixed(tax_breakdown=[{"tax_rate": 10, "amount": 1100}, {"tax_rate": -1, "amount": 1010}]),
        )
        for parsed in bad:
            parts = split_receipt(parsed)
            self.assertEqual(len(parts), 1)
            record = receipt_to_record(parts[0])
            self.assertEqual(record["税率(%)"], -1)
            self.assertEqual(record["税込金額"], parsed["amount"])
            self.assertIn(MIXED_RATE_MARK, record["摘要・品目"])

    def test_dining_rule_uses_the_whole_receipt(self):
        parsed = _mixed(
            category="接待交際費", amount=24000, party_count=2,
            tax_breakdown=[
                {"tax_rate": 10, "amount": 15000, "tax_amount": 0, "category": "会議費"},
                {"tax_rate": 8, "amount": 9000, "tax_amount": 0, "category": "会議費"},
            ],
        )
        records = [receipt_to_record(p) for p in split_receipt(parsed)]
        self.assertEqual([r["勘定科目"] for r in records], ["接待交際費", "接待交際費"])

    def test_prompt_and_schema_ask_for_the_breakdown(self):
        self.assertIn("tax_breakdown", receipt_prompt())
        self.assertIn("tax_breakdown", receipt_schema()["required"])


def _load(path, names, extra):
    tree = ast.parse((REPO / path).read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(nodes) == len(names), [n.name for n in nodes]
    ns = {**vars(un_common), **vars(un_receipt), **extra}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), path, "exec"), ns)
    return ns


class ProRegisterTest(unittest.TestCase):
    def setUp(self):
        self.state = {
            "records": [], "processed_hashes": set(), "saved_images": {},
            "keep_images": True, "export_dirty": False,
        }
        self.monthly = []
        self.ns = _load("kakutei_pro.py", {"_register_prepared"}, {
            "st": types.SimpleNamespace(session_state=self.state),
            "datetime": datetime, "timezone": timezone,
            "remember_monthly_use": self.monthly.append,
            "maybe_confirm_referral": lambda: None,
            "in_android_app": lambda: False,
        })

    def _register(self, parsed, digest):
        prep = {"ext": "jpg", "payload_bytes": b"j", "digest": digest}
        return self.ns["_register_prepared"](prep, parsed)

    def test_one_receipt_two_rows_counts_once(self):
        rows = self._register(_mixed(), "a")
        self.assertEqual(len(rows), 2)
        self.assertEqual(self.monthly, [1])
        self.assertEqual(len({r["画像ファイル名"] for r in rows}), 1)
        self.assertEqual(len(self.state["saved_images"]), 1)
        self.assertEqual(self._register(_mixed(), "b"), [])  # 撮り直しは二重登録しない
        self.assertEqual(len(self.state["records"]), 2)

    def test_two_parts_with_the_same_amount_keep_both(self):
        rows = self._register(_mixed(amount=2000, tax_breakdown=[
            {"tax_rate": 10, "amount": 1000, "tax_amount": 90},
            {"tax_rate": 8, "amount": 1000, "tax_amount": 74},
        ]), "a")
        self.assertEqual(len({r["_row_hash"] for r in rows}), 2)

    def test_receipt_saved_before_splitting_is_not_added_again(self):
        self._register(_mixed(tax_breakdown=[]), "a")
        self.assertEqual(self._register(_mixed(), "b"), [])


class UnBatchTest(unittest.TestCase):
    def _run(self, parsed_list, inserted=None):
        saved, awards, state = [], [], {}
        def save(email, rows):
            saved.extend(rows)
            return len(rows) if inserted is None else inserted
        ns = _load("un_cashflow.py", {"_store_receipt_batch"}, {
            "st": types.SimpleNamespace(session_state=state),
            "_existing_receipt_records": lambda df: [],
            "save_transactions_to_db": save,
            "award_un_db": lambda email, amount, reason: awards.append(amount),
            "friendly_ocr_error": str,
            "RECEIPT_UN_REWARD": 20,
        })
        entries = [
            {"prep": {"digest": str(i), "is_pdf": True, "payload_bytes": b"p",
                      "raw_bytes": b"p", "filename": "r.pdf", "declared_mime": ""},
             "parsed": parsed, "error": None}
            for i, parsed in enumerate(parsed_list)
        ]
        outcomes = ns["_store_receipt_batch"](entries, "a@b.jp", None, keep_image=True)
        return saved, awards, outcomes, state

    def test_split_receipt_saves_two_rows_and_awards_once(self):
        saved, awards, outcomes, state = self._run([_mixed()])
        self.assertEqual([(r["tax_rate"], r["amount"]) for r in saved], [(10, 1100), (1, 1010)])
        self.assertEqual(awards, [20])
        record, added, error = outcomes[0]
        self.assertEqual((record["税込金額"], added, error), (2110, 1, ""))
        self.assertIn("2行に分けました", record["_split"])
        self.assertEqual(len(state["un_saved_images"]), 1)
        self.assertEqual(len(state["un_image_index"]), 2)

    def test_same_receipt_twice_in_one_batch_is_saved_once(self):
        saved, awards, outcomes, _state = self._run([_mixed(), _mixed()])
        self.assertEqual(len(saved), 2)
        self.assertEqual([o[1] for o in outcomes], [1, 0])


if __name__ == "__main__":
    unittest.main()
