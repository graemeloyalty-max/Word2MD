import pandas as pd
import pytest

from gterm.data import polymarket as pm

EVENTS = [{"id": "1", "title": "Fed Decision in December?", "slug": "fed-dec", "volume24hr": 1000, "volume": 5e6, "liquidity": 2e5,
           "endDate": "2026-12-10T00:00:00Z", "tags": [{"label": "Fed Rates"}],
           "markets": [{"id": "a", "question": "No change?", "groupItemTitle": "No change", "outcomes": '["Yes", "No"]',
                        "outcomePrices": '["0.70", "0.30"]', "clobTokenIds": '["t1", "t2"]', "volume24hr": 600, "liquidity": "1000",
                        "endDate": "2026-12-10", "active": True, "closed": False},
                       {"id": "b", "question": "25 bps cut?", "groupItemTitle": "25 bps decrease", "outcomes": '["Yes", "No"]',
                        "outcomePrices": '["0.28", "0.72"]', "clobTokenIds": '["t3", "t4"]', "active": True, "closed": False},
                       {"id": "c", "question": "old", "outcomePrices": '["1", "0"]', "closed": True}]},
          {"id": "2", "title": "Empty", "markets": []}]


def test_parse_events_sorts_outcomes_and_skips_closed():
    evts = pm.parse_events(EVENTS)
    assert len(evts) == 1  # event without open markets dropped
    e = evts[0]
    assert [m.label for m in e.markets] == ["No change", "25 bps decrease"]  # most likely first, closed market skipped
    assert e.markets[0].prices == [0.70, 0.30] and e.markets[0].token_ids == ["t1", "t2"]
    assert e.url == "https://polymarket.com/event/fed-dec" and e.tags == ["Fed Rates"]
    df = pm.to_frame(evts)
    assert df.loc[0, "Leading outcome"] == "No change" and df.loc[0, "Probability"] == 0.70 and df.loc[0, "Outcomes"] == 2


def test_parse_history():
    s = pm.parse_history({"history": [{"t": 1793491258, "p": 0.0035}, {"t": 1793577643, "p": "0.01"}]})
    assert list(s.values) == [0.0035, 0.01] and s.index.is_monotonic_increasing
    assert pm.parse_history({}).empty


def test_bad_numbers_dont_crash():
    e = pm.parse_events([{"id": "x", "title": "t", "markets": [{"id": "m", "outcomePrices": "not json", "volume24hr": None}]}])
    assert e[0].markets[0].prices == [] and e[0].markets[0].volume_24h == 0.0
