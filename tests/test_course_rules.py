from __future__ import annotations

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd
import requests

from agent import course_rules
from scripts.course_review import inventory
from web import practice

NOW = pd.Timestamp("2026-01-02", tz="UTC")


def candles(n=21):
    return pd.DataFrame({
        "open_time": pd.date_range("2026-01-01", periods=n, freq="5min", tz="UTC"),
        "open": 100., "close": 100., "high": 105., "low": 95.,
        "volume": 100., "taker_buy_base": 60.,
    })


class Rules(unittest.TestCase):
    def test_annotated_levels(self):
        self.assertEqual(course_rules.untouched_levels("low", [(0, 2), (1, 3), (2, 4)], [2, 3, 4, 3]), [2])
        self.assertEqual(course_rules.untouched_levels("high", [(0, 4), (1, 3)], [4, 3, 3]), [4])

    def test_flat_structure(self):
        self.assertTrue(course_rules.flat_check([3, 3, 5], False))
        self.assertFalse(course_rules.flat_check([3, 3, 5], True))
        self.assertFalse(course_rules.flat_check([5, 3, 5], False))
        self.assertIsNone(course_rules.flat_check([3, 3, 5], None))

    def test_impulse_checks_in_both_directions(self):
        for sign in (1, -1):
            self.assertTrue(all(course_rules.impulse_check(
                [100 + sign*x for x in (0, 10, 6, 25, 18, 29)]).values()))
        result = course_rules.impulse_check([0, 10, 8, 13, 9, 18])
        self.assertFalse(result["wave4_outside_wave1"])
        self.assertFalse(result["wave3_not_shortest"])
        self.assertIsNone(course_rules.impulse_check([0, 10, 8, 13, 9, None]))

    def test_annotated_zigzags(self):
        self.assertIsNone(course_rules.zigzag_check(["ABC", "flat", None]))
        self.assertFalse(course_rules.zigzag_check(["WXY", "flat", "ABC"]))
        self.assertTrue(course_rules.zigzag_check(["ABC", "WXY", "ABC", "flat", "ABC"]))

    def test_small_candle_and_retest(self):
        df = candles(22)
        df.loc[20, ["high", "close"]] = [107, 106]
        df.loc[21, ["low", "open", "close", "high"]] = [104, 105, 106, 107]
        last = course_rules.classify(df, "5m", NOW).iloc[-1]
        self.assertTrue(last.small_symmetric)
        self.assertTrue(last.retest)

    def test_profile_needs_complete_levels_and_excludes_current_bar(self):
        a = dict(closed=1, volume=10, levels=[[10, 4, 3], [11, 1, 2]])
        b = dict(closed=1, volume=10, levels=[[10, 2, 1], [11, 4, 3]])
        self.assertEqual(course_rules.range_poc([b, a]), 10)
        self.assertIsNone(course_rules.range_poc([a, dict(b, volume=11)]))
        self.assertIsNone(course_rules.range_poc([a, dict(b, closed=0)]))
        f = course_rules.footprint(dict(low=10, high=12, close=11, volume=100, levels=[[12, 90, 10]]), [a, b])
        self.assertEqual(f["range_poc"], 10)
        self.assertTrue(f["touch_range_poc"])

    def test_patterns(self):
        for high, low, close, expected in [
            (106, 95, 106, "ruptura_alta"), (105, 94, 94, "ruptura_baja"),
            (106, 95, 101, "barrida_alta"), (105, 94, 99, "barrida_baja"),
            (105, 95, 105, "dentro"), (106, 95, 105, "ambigua"), (106, 94, 98, "ambigua"),
        ]:
            with self.subTest(expected=expected):
                df = candles()
                df.loc[20, ["high", "low", "close", "volume"]] = high, low, close, 150
                result = course_rules.classify(df, "5m", NOW).iloc[-1]
                self.assertEqual(expected, result.pattern)
                self.assertEqual(result.delta, -30)
                self.assertEqual(result.volume_x, 1.5)
                self.assertTrue(result.spike)

    def test_incomplete_or_broken_window(self):
        df = candles()
        self.assertTrue(course_rules.classify(df, "5m", df.open_time.iloc[-1]).empty)
        self.assertTrue(course_rules.classify(df.drop(6), "5m", NOW).empty)
        self.assertTrue(course_rules.classify(candles(22).drop(6), "5m", NOW).empty)
        df["closed"] = 1
        df.loc[20, "closed"] = 0
        self.assertTrue(course_rules.classify(df, "5m", NOW).empty)
        df.loc[20, "closed"] = 1
        df.loc[10, "volume"] = None
        self.assertTrue(course_rules.classify(df, "5m", NOW).empty)

    def test_no_lookahead_and_double_break(self):
        df = candles(23)
        df.loc[20, ["high", "close"]] = [107, 106]
        df.loc[21, ["open", "high", "close"]] = [106, 106, 102]
        df.loc[22, ["high", "close"]] = [118, 116]
        result = course_rules.classify(df, "5m", NOW)
        self.assertTrue(result.iloc[-1].double_break)
        pd.testing.assert_series_equal(result.iloc[0], course_rules.classify(df.iloc[:21], "5m", NOW).iloc[0])

    def test_pullback(self):
        df = candles()
        df.loc[15, "close"] = 104
        df.loc[16, "open"] = 104
        df.loc[20, "close"] = 102
        df.loc[16:, "volume"] = 90
        self.assertTrue(course_rules.classify(df, "5m", NOW).iloc[-1].pullback_quieter)
        df.loc[16:, "volume"] = 100
        self.assertFalse(course_rules.classify(df, "5m", NOW).iloc[-1].pullback_quieter)

    def test_zone_requires_manual_evidence(self):
        zones = dict(poi=(1, 6), cluster=(2, 5), block=(3, 4), liquidity=(7, 8), imbalance=(9, 10))
        self.assertTrue(course_rules.zone_check("long", zones, True))
        self.assertFalse(course_rules.zone_check("long", zones, False))
        self.assertFalse(course_rules.zone_check("short", zones, True))
        self.assertIsNone(course_rules.zone_check("short", {}, True))

    def test_new_transcripts_are_pending(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.json"
            path.write_text('{"segments":[{"start":62,"text":"volumen"}]}')
            self.assertEqual(inventory(Path(tmp)), [])
            path.with_suffix(".txt").touch()
            item = inventory(Path(tmp))[0]
            self.assertEqual(item["candidates"], ["01:02 volumen"])
            self.assertIsNone(item["references"])


class Practice(unittest.TestCase):
    def test_daily_case(self):
        df = candles(50)
        args = df, NOW, "Binance", date(2026, 1, 2)
        x = practice._case(*args)
        self.assertEqual(x, practice._case(*args))
        self.assertEqual(len(x["bars"]), 21)
        self.assertNotIn("footprint", x)

    def test_offline_fallback(self):
        with patch.object(course_rules, "atas_frame", return_value=pd.DataFrame()), \
             patch.object(practice, "_binance", side_effect=[requests.Timeout(), candles()]):
            self.assertEqual(practice.latest()["source"], "Binance")

    def test_prefer_last_closed_atas(self):
        df = candles()
        df.open_time = pd.date_range(end=pd.Timestamp.now(tz="UTC").floor("5min") - pd.Timedelta(minutes=5),
                                     periods=21, freq="5min")
        df["closed"] = 1
        with patch.object(course_rules, "atas_frame", return_value=df), \
             patch.object(practice, "_binance") as remote:
            self.assertEqual(practice.latest()["source"], "ATAS")
            remote.assert_not_called()
