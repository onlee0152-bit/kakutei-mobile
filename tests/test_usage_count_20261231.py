"""利用状況の回数（2026-12-31 ONLEE）。個人を特定する情報を送らないことと、数える場所。"""
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import usage_count  # noqa: E402

PRO = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")
SQL = (REPO / "sql/app_usage_counts.sql").read_text(encoding="utf-8")


def test_sends_only_name_count_and_seconds():
    sent = []
    original = usage_count._post
    usage_count._post = lambda url, key, payload: sent.append((url, json.loads(payload)))
    try:
        usage_count.count("https://db.example", "k", "trial_read_ok", 2.5).join()
        assert usage_count.count("https://db.example", "k", "unknown") is None
        assert usage_count.count("", "", "app_open") is None
        assert usage_count.count("https://db.example", "k", "member_batch_ng", times=0) is None
    finally:
        usage_count._post = original
    assert sent == [
        ("https://db.example/rest/v1/rpc/app_count",
         {"p_event": "trial_read_ok", "p_seconds": 2.5, "p_times": 1})
    ]


def test_database_accepts_exactly_the_app_events():
    block = SQL[SQL.index("p_event not in (") : SQL.index(") then")]
    assert set(re.findall(r"'([a-z_]+)'", block)) == set(usage_count.EVENTS)


def test_every_event_is_counted_somewhere():
    for event in usage_count.EVENTS:
        assert f'"{event}"' in PRO, event
