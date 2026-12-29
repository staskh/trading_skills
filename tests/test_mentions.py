# ABOUTME: Tests for ticker mention counts and sentiment from the AssetFeed API.
# ABOUTME: All API responses are mocked; no network access or real key is used.

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from trading_skills.mentions import API_URL, get_ticker_mentions

SCRIPT = Path(__file__).parents[1] / ".claude/skills/ticker-mentions/scripts/mentions.py"

# Thursday 2026-03-12: the latest point is Tuesday, the day before yesterday.
TODAY = date(2026, 3, 12)
# Wed, Thu, Fri, Sat, Sun, Mon, Tue
DATES = [f"2026-03-{d:02d}" for d in range(4, 11)]
COUNTS = [100, 120, 80, 20, 10, 140, 330]
INDEX = [40, 50, 60, 55, 45, 50, 70]


def _response(values=None, dates=DATES, status=200, body=None):
    resp = MagicMock()
    resp.status_code = status
    if body is None:
        body = {
            "success": True,
            "data": {
                "asset": {"class": "stock", "identifier": "NVDA", "name": "NVIDIA"},
                "series": [{"date": d, "value": v} for d, v in zip(dates, values)],
            },
        }
    resp.json.return_value = body
    return resp


def _run(mentions, index, today=TODAY, **kwargs):
    """Call get_ticker_mentions with the two chart responses mocked."""
    by_kind = {"mentions": mentions, "index": index}
    with (
        patch("trading_skills.mentions.load_dotenv"),
        patch("trading_skills.mentions._utc_today", return_value=today),
        patch(
            "trading_skills.mentions.requests.get",
            side_effect=lambda url, **kw: by_kind[kw["params"]["kind"]],
        ) as get,
    ):
        return get_ticker_mentions("nvda", **kwargs), get


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setenv("ASSETFEED_API_KEY", "test-key")


def test_requests_seven_days_with_bearer_key():
    _, get = _run(_response(COUNTS), _response(INDEX))

    assert [c.args[0] for c in get.call_args_list] == [API_URL, API_URL]
    assert [c.kwargs["params"] for c in get.call_args_list] == [
        {"class": "stock", "identifier": "NVDA", "kind": kind, "days": 7}
        for kind in ("mentions", "index")
    ]
    assert all(
        c.kwargs["headers"] == {"Authorization": "Bearer test-key"} for c in get.call_args_list
    )


def test_compares_latest_session_with_other_sessions_only():
    result, _ = _run(_response(COUNTS), _response(INDEX))

    mentions = result["mentions"]
    assert result["latest_date"] == "2026-03-10"
    assert result["name"] == "NVIDIA"
    assert mentions["total"] == 800
    # Sessions before Tuesday: 100, 120, 80, 140. The weekend (20, 10) is left out.
    assert mentions["latest_session"] == {"date": "2026-03-10", "mentions": 330}
    assert mentions["usual_session"] == 110
    assert mentions["latest_vs_usual"] == 3.0
    assert [p["market_open"] for p in mentions["series"]] == [
        True,
        True,
        True,
        False,
        False,
        True,
        True,
    ]


@pytest.mark.parametrize("last_day", range(7, 14))
def test_flat_weekdays_and_quiet_weekends_give_no_false_change(last_day):
    """Whatever day the week ends on, a normal weekend drop is not a change."""
    days = [date(2026, 3, d) for d in range(last_day - 6, last_day + 1)]
    counts = [200 if d.weekday() >= 5 else 1000 for d in days]

    result, _ = _run(
        _response(counts, [str(d) for d in days]),
        _response(INDEX, [str(d) for d in days]),
        today=date(2026, 3, last_day + 2),
    )

    mentions = result["mentions"]
    assert mentions["latest_vs_usual"] == 1.0
    assert date.fromisoformat(mentions["latest_session"]["date"]).weekday() < 5


def test_market_holiday_is_not_part_of_the_baseline():
    # 2026-01-19 (Martin Luther King Jr. Day) is a weekday without a session.
    days = [f"2026-01-{d}" for d in range(14, 21)]
    counts = [1000, 1000, 1000, 200, 200, 200, 1000]

    result, _ = _run(_response(counts, days), _response(INDEX, days), today=date(2026, 1, 22))

    assert result["mentions"]["usual_session"] == 1000
    assert result["mentions"]["latest_vs_usual"] == 1.0


def test_no_comparison_with_too_few_other_sessions():
    result, _ = _run(_response([100, 120, 80], DATES[:3]), _response([1, 2, 3], DATES[:3]))

    mentions = result["mentions"]
    assert mentions["usual_session"] is None
    assert mentions["latest_vs_usual"] is None
    assert "not enough" in mentions["comparison_note"]


def test_null_sentiment_days_are_not_zero():
    result, _ = _run(_response(COUNTS), _response([40, 50, None, 55, 45, 50, None]))

    sentiment = result["sentiment"]
    assert sentiment["average"] == 48
    assert sentiment["days_with_value"] == 5
    assert sentiment["latest"] == {"date": "2026-03-10", "value": None}
    assert sentiment["series"][2] == {"date": "2026-03-06", "value": None}


def test_all_sentiment_days_null():
    result, _ = _run(_response(COUNTS), _response([None] * 7))

    assert result["sentiment"]["average"] is None
    assert result["sentiment"]["days_with_value"] == 0


def test_null_mention_days_are_not_zero():
    result, _ = _run(_response([100, None, 80, 20, 10, 140, 330]), _response(INDEX))

    assert result["mentions"]["total"] == 680
    assert result["mentions"]["usual_session"] == 100


def test_unfinished_current_day_is_ignored():
    result, _ = _run(_response(COUNTS), _response(INDEX), today=date(2026, 3, 10))

    assert result["latest_date"] == "2026-03-09"


def test_data_delay_names_the_latest_day():
    result, _ = _run(_response(COUNTS), _response(INDEX))

    assert result["data_delay"] == "daily data, latest day 2026-03-10 UTC"


def test_missing_key_makes_no_request(monkeypatch):
    monkeypatch.delenv("ASSETFEED_API_KEY")

    result, get = _run(_response(COUNTS), _response(INDEX))

    assert "ASSETFEED_API_KEY" in result["error"]
    assert result["data_delay"] == "n/a"
    get.assert_not_called()


def test_api_error_message_is_returned():
    refused = _response(
        status=422, body={"success": False, "error": {"message": "No data for this asset."}}
    )

    result, _ = _run(refused, _response(INDEX))

    assert result["error"] == "AssetFeed API 422: No data for this asset."
    assert "mentions" not in result


@pytest.mark.parametrize(
    "status, code, message",
    [
        (401, "invalid_api_key", "the API key was not accepted, check ASSETFEED_API_KEY"),
        (401, "unauthenticated", "the API key was not accepted, check ASSETFEED_API_KEY"),
        (403, "tier_restricted", "this key does not include that many days, use --days 7"),
        (429, "credits_exhausted", "this key has no requests left for now"),
        (429, "insufficient_credits", "this key has no requests left for now"),
        (429, "member_limit_reached", "this key has no requests left for now"),
        (429, "rate_limited", "too many requests for now, try again later"),
    ],
)
def test_refused_key_gets_a_clear_message(status, code, message):
    refused = _response(
        status=status, body={"success": False, "error": {"code": code, "message": "server text"}}
    )

    result, get = _run(refused, _response(INDEX))

    assert result["error"] == f"AssetFeed API {status}: {message}"
    assert "mentions" not in result
    assert get.call_count == 1


def test_longer_window_is_requested_when_asked():
    _, get = _run(_response(COUNTS), _response(INDEX), days=30)

    assert [c.kwargs["params"]["days"] for c in get.call_args_list] == [30, 30]


def test_sentiment_failure_keeps_mentions():
    result, _ = _run(_response(COUNTS), _response(status=429, body={}))

    assert result["mentions"]["total"] == 800
    assert result["sentiment"] is None
    assert result["sentiment_error"] == "AssetFeed API 429: this key has no requests left for now"


def test_empty_series_is_an_error_not_zero():
    result, _ = _run(_response([], []), _response([], []))

    assert result["error"] == "No mention data returned for NVDA"


def test_cli_prints_json_and_exits_1_on_error(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("mentions_cli", SCRIPT)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.delenv("ASSETFEED_API_KEY")
    monkeypatch.setattr(sys, "argv", ["mentions.py", "spy", "--class", "etf"])

    with patch("trading_skills.mentions.load_dotenv"), pytest.raises(SystemExit) as exit_info:
        cli.main()

    assert exit_info.value.code == 1
    output = json.loads(capsys.readouterr().out)
    assert output["symbol"] == "SPY"
    assert output["asset_class"] == "etf"
    assert output["generated_at"].endswith("ET")
