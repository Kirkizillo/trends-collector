import os
import sys
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import trends


@pytest.fixture
def client():
    with patch("trends.TrendReq") as req, patch("trends.time.sleep") as sleep:
        yield req, req.return_value, sleep


def table(*titles):
    return pd.DataFrame({"query": titles, "value": [100] * len(titles)})


def test_rows_of_both_lists(client):
    _, api, _ = client
    api.related_queries.return_value = {"t": {"top": table("a b"), "rising": table("ñ")}}
    assert trends.Trends(200).related("t", "XX", "now 1-d") == [
        ("queries_top", "a b", "100", "https://trends.google.com/trends/explore?q=a+b&geo=XX&date=now+1-d"),
        ("queries_rising", "ñ", "100", "https://trends.google.com/trends/explore?q=%C3%B1&geo=XX&date=now+1-d")]
    assert api.build_payload.call_args.kwargs == {"kw_list": ["t"], "timeframe": "now 1-d", "geo": "XX"}


@pytest.mark.parametrize("answer", [None, {}, {"t": {"top": None, "rising": None}}, {"t": {"top": table(), "rising": None}}])
def test_no_data_is_not_an_error(client, answer):
    client[1].related_queries.return_value = answer
    assert trends.Trends(200).related("t", "WW", "now 4-H") == []
    assert client[1].build_payload.call_args.kwargs["geo"] == ""


def test_waits_between_searches(client):
    _, api, sleep = client
    api.related_queries.return_value = {}
    searcher = trends.Trends(200)
    searcher.related("t", "XX", "now 4-H")
    sleep.assert_not_called()
    searcher.related("t", "XX", "now 4-H")
    assert 180 <= sleep.call_args.args[0] <= 211


def test_rate_limit_retries_once_with_the_same_search(client):
    req, api, sleep = client
    api.related_queries.side_effect = [Exception("You have reached your quota limit"), {}]
    trends.Trends(200).related("t", "XX", "now 1-d")
    assert req.call_count == 2 and 80 <= sleep.call_args.args[0] <= 180
    assert api.build_payload.call_args.kwargs["timeframe"] == "now 1-d"


def test_headlines():
    feed = MagicMock(text="<rss><channel><item><title> uno </title></item><item><title/></item></channel></rss>")
    with patch("trends.requests.get", return_value=feed) as get:
        assert trends.headlines("XX") == ["uno"]
        assert trends.headlines("WW") == []
    assert get.call_count == 1


def test_headlines_never_raise():
    with patch("trends.requests.get", side_effect=trends.requests.ConnectionError), patch("trends.time.sleep"):
        assert trends.headlines("XX") == []
