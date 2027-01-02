"""流入元（utm）ごとの回数（2027-01-02 会議室319・322行）。決めた値だけを送ることと、数える場所。"""
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import usage_count  # noqa: E402

PRO = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")
SQL = (REPO / "sql/app_source_counts.sql").read_text(encoding="utf-8")


def test_only_known_values_are_kept():
    params = {
        "utm_source": "X",
        "utm_medium": "social",
        "utm_campaign": "reshitoru_app_launch",
    }
    assert usage_count.utm_from_params(params) == {
        "source": "x", "medium": "social", "campaign": "reshitoru_app_launch",
    }
    odd = {"utm_source": "someone@example.com", "utm_medium": ["pr"], "utm_campaign": ""}
    assert usage_count.utm_from_params(odd) == {
        "source": "other", "medium": "pr", "campaign": "none",
    }
    assert usage_count.utm_from_params({}) == {
        "source": "none", "medium": "none", "campaign": "none",
    }
    assert usage_count.utm_from_params(None)["source"] == "none"


def test_sends_only_event_and_three_picked_values():
    sent = []
    original = usage_count._post
    usage_count._post = lambda url, key, payload: sent.append((url, json.loads(payload)))
    try:
        usage_count.count_source(
            "https://db.example", "k", "app_open",
            {"source": "accountant", "medium": "email", "campaign": "reshitoru_app_launch"},
        ).join()
        usage_count.count_source(
            "https://db.example", "k", "signup", {"source": "https://evil.example/?a=b"}
        ).join()
        assert usage_count.count_source("https://db.example", "k", "trial_read_ok", {}) is None
        assert usage_count.count_source("", "", "app_open", {}) is None
    finally:
        usage_count._post = original
    assert sent == [
        ("https://db.example/rest/v1/rpc/app_count_source",
         {"p_event": "app_open", "p_source": "accountant", "p_medium": "email",
          "p_campaign": "reshitoru_app_launch"}),
        ("https://db.example/rest/v1/rpc/app_count_source",
         {"p_event": "signup", "p_source": "other", "p_medium": "none", "p_campaign": "none"}),
    ]


def test_database_lists_match_the_app():
    events = SQL[SQL.index("p_event not in (") : SQL.index(") then")]
    assert set(re.findall(r"'([a-z_]+)'", events)) == set(usage_count.SOURCE_EVENTS)
    src = SQL[SQL.index("p_source not in (") : SQL.index("p_source := 'other'")]
    assert set(re.findall(r"'([a-z_]+)'", src)) == set(usage_count.UTM_SOURCES) | {"other", "none"}
    med = SQL[SQL.index("p_medium not in (") : SQL.index("p_medium := 'other'")]
    assert set(re.findall(r"'([a-z_]+)'", med)) == set(usage_count.UTM_MEDIUMS) | {"other", "none"}
    camp = SQL[SQL.index("p_campaign not in (") : SQL.index("p_campaign := 'other'")]
    assert set(re.findall(r"'([a-z_]+)'", camp)) == set(usage_count.UTM_CAMPAIGNS) | {"other", "none"}


def test_no_personal_columns():
    table = SQL[SQL.index("create table") : SQL.index(");")]
    for word in ("email", "ip", "device", "url", "user"):
        assert not re.search(rf"\b{word}\b", table), word


def test_app_remembers_utm_before_counting_open():
    assert PRO.index("remember_utm()\ncount_usage_once(\"app_open\")") > 0
    assert "usage_count.count_source(" in PRO
