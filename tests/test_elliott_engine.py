"""Synthetic structures for the Elliott engine. Each test draws a textbook shape and
checks that the rules from reglas-pappe.yaml accept or kill it as the course says."""

from __future__ import annotations

import math
import unittest

import numpy as np
import pandas as pd

from agent import elliott_engine as ee


def bars(waypoints: list[tuple[int, float]], wiggle: float = 0.0) -> pd.DataFrame:
    """Candles that walk straight between (bar index, price) waypoints."""
    closes = []
    for (i0, p0), (i1, p1) in zip(waypoints, waypoints[1:]):
        closes.extend(np.linspace(p0, p1, i1 - i0, endpoint=False))
    closes.append(waypoints[-1][1])
    c = np.array(closes, dtype=float)
    o = np.concatenate([[c[0]], c[:-1]])
    spread = np.maximum(np.abs(c - o), c * 0.002)
    df = pd.DataFrame({
        "open_time": pd.date_range("2025-01-01", periods=len(c), freq="1D", tz="UTC"),
        "open": o, "close": c,
        "high": np.maximum(o, c) + spread * 0.25 + wiggle,
        "low": np.minimum(o, c) - spread * 0.25 - wiggle,
        "volume": np.full(len(c), 100.0),
    })
    return df


def manual(df: pd.DataFrame, pts: list[tuple[int, float]], labels: list[str], tf: str = "4h") -> dict:
    points = [{"t": df["open_time"].iloc[i].isoformat(), "precio": p} for i, p in pts]
    return ee.evaluate_manual(df, tf, points, labels)


IMPULSE = [(0, 100), (20, 120), (32, 108), (60, 150), (72, 138), (90, 160)]


def approx(a: float, b: float, rel: float = 1e-6) -> bool:
    return math.isclose(a, b, rel_tol=rel, abs_tol=1e-9)


class TestElliottEngine(unittest.TestCase):
    def test_rulebook_loads_with_unique_ids(self) -> None:
        rules = ee.rulebook()["rules"]
        assert "IMP-D4" in rules and rules["IMP-D4"]["tipo"] == "dura"
        assert ee.zones("IMP-G1")["comun"] == [[0.5, 0.786]]


    def test_grade_uses_yaml_zones(self) -> None:
        z = ee.zones("IMP-G1")
        assert ee.grade(0.618, z) == "comun"
        assert ee.grade(0.42, z) == "raro"
        assert ee.grade(0.886, z) == "peligro"
        assert ee.grade(0.1, z) == "fuera"


    def test_textbook_impulse_is_valid(self) -> None:
        df = bars(IMPULSE)
        res = manual(df, IMPULSE, ["1", "2", "3", "4", "5"])
        names = [r["estructura"] for r in res["validos"]]
        assert "impulso" in names
        imp = next(r for r in res["validos"] if r["estructura"] == "impulso")
        assert all(c["ok"] for c in imp["checks"] if c["tipo"] == "dura")
        # A clean impulse has no overlap, so it can't be a contracting diagonal.
        assert "diagonal_contractiva" not in names


    def test_wave4_overlap_kills_impulse(self) -> None:
        pts = [(0, 100), (20, 120), (32, 108), (60, 150), (72, 118), (90, 160)]
        res = manual(bars(pts), pts, ["1", "2", "3", "4", "5"])
        rejected = {r["estructura"]: r for r in res["rechazados"]}
        assert "impulso" in rejected
        failed = {c["id"] for c in rejected["impulso"]["checks"] if c["ok"] is False}
        assert {"IMP-D3", "IMP-D4"} & failed


    def test_wave4_touching_0618_kills_impulse(self) -> None:
        # Wave 3 = 108 -> 150 (42). 0.618 retrace = 124.0; wave 1 ends at 120 so no overlap.
        pts = [(0, 100), (20, 120), (32, 108), (60, 150), (72, 123.5), (90, 160)]
        res = manual(bars(pts), pts, ["1", "2", "3", "4", "5"])
        imp = next(r for r in res["rechazados"] if r["patron"] == "impulso")
        assert any(c["id"] == "IMP-D4" and c["ok"] is False for c in imp["checks"])


    def test_wave3_shortest_kills_impulse(self) -> None:
        pts = [(0, 100), (20, 130), (32, 115), (50, 140), (60, 135), (90, 175)]
        res = manual(bars(pts), pts, ["1", "2", "3", "4", "5"])
        imp = [r for r in res["rechazados"] if r["patron"] == "impulso"]
        assert imp, "una 3 más corta que 1 y 5 no puede ser impulso"


    def test_wave2_beyond_origin_kills(self) -> None:
        pts = [(0, 100), (20, 120), (32, 98)]
        res = manual(bars(pts), pts, ["1", "2"])
        assert not [r for r in res["validos"] if r["patron"] == "impulso"]


    def test_partial_impulse_projects_wave3_and_invalidation(self) -> None:
        pts = [(0, 100), (20, 120), (32, 108)]
        res = manual(bars(pts), pts, ["1", "2"])
        imp = next(r for r in res["validos"] if r["patron"] == "impulso")
        proj = imp["proyeccion"]
        assert proj["siguiente"] == "3"
        assert proj["direccion"] == "long"
        zone = proj["zonas"][0]
        assert approx(zone["desde"], 108 + 1.618 * 20)
        assert approx(proj["invalidacion"]["precio"], 100)


    def test_wave4_invalidation_is_tighter_of_overlap_and_0618(self) -> None:
        pts = [(0, 100), (20, 120), (32, 108), (60, 150)]
        res = manual(bars(pts), pts, ["1", "2", "3"])
        proj = next(r for r in res["validos"] if r["patron"] == "impulso")["proyeccion"]
        # 0.618 of 42 below 150 = 124.04, above the end of 1 (120): that's the kill line.
        assert approx(proj["invalidacion"]["precio"], 150 - 0.618 * 42)
        assert proj["invalidacion"]["regla"] == "IMP-D4"


    def test_zigzag_c_zone_and_b_rules(self) -> None:
        pts = [(0, 200), (20, 160), (30, 176)]  # A down 40, B up 16 (0.4)
        res = manual(bars(pts), pts, ["A", "B"])
        zz = next(r for r in res["validos"] if r["patron"] == "zigzag")
        zone = zz["proyeccion"]["zonas"][0]
        assert zz["proyeccion"]["direccion"] == "short"
        assert approx(zone["hasta"], 176 - 1.0 * 40)
        assert approx(zone["desde"], 176 - 1.236 * 40)
        assert any(c["id"] == "EXP-B1" for c in zz["checks"])


    def test_regular_flat_needs_c_to_take_a_end(self) -> None:
        ok = [(0, 100), (20, 120), (40, 101), (60, 123)]   # B at 0.95, C takes A's end (120)
        bad = [(0, 100), (20, 120), (40, 101), (60, 117)]  # C fails to take it
        assert any(r["estructura"] == "flat_regular" for r in manual(bars(ok), ok, ["A", "B", "C"])["validos"])
        res = manual(bars(bad), bad, ["A", "B", "C"])
        assert not any(r["estructura"] == "flat_regular" for r in res["validos"])


    def test_expanding_vs_running_flat(self) -> None:
        expanding = [(0, 100), (20, 120), (40, 92), (60, 137)]  # B 1.4, C beyond A's end
        running = [(0, 100), (20, 120), (40, 92), (60, 112)]   # B 1.4, C stays below A's end (120)
        e = manual(bars(expanding), expanding, ["A", "B", "C"])
        r = manual(bars(running), running, ["A", "B", "C"])
        assert any(x["estructura"] == "flat_expansivo" for x in e["validos"])
        assert any(x["estructura"] == "flat_running" for x in r["validos"])


    def test_deep_x_flags_flat_or_triangle_in_y(self) -> None:
        # The BTC case: W 40,750 -> 51,050, X back to 42,480 (0.83).
        pts = [(0, 40750), (30, 51050), (50, 42480)]
        res = manual(bars(pts), pts, ["W", "X"])
        wxy = next(r for r in res["validos"] if r["patron"] == "doble_zigzag")
        assert any(c["id"] == "WXY-X1" for c in wxy["checks"])
        zone = wxy["proyeccion"]["zonas"][0]
        assert "flat o triángulo" in zone["nota"]


    def test_deep_x_with_zigzag_y_is_penalized_not_killed(self) -> None:
        pts = [(0, 40750), (30, 51050), (50, 42480), (80, 53000)]
        res = manual(bars(pts), pts, ["W", "X", "Y"])
        wxy = next((r for r in res["validos"] if r["patron"] == "doble_zigzag"), None)
        assert wxy is not None  # DEC-2: penalize, don't kill
        assert any(c["id"] == "WXY-X1" and c["penalty"] < 0 for c in wxy["checks"])


    def test_triangle_contracting_rules(self) -> None:
        good = [(0, 100), (20, 130), (35, 108), (48, 124), (58, 112), (66, 119)]
        res = manual(bars(good), good, ["A", "B", "C", "D", "E"])
        assert any(r["patron"] == "triangulo" for r in res["validos"])
        bad = [(0, 100), (20, 130), (35, 108), (48, 135), (58, 112), (66, 119)]  # C beyond A
        res = manual(bars(bad), bad, ["A", "B", "C", "D", "E"])
        assert not any(r["estructura"] == "triangulo" for r in res["validos"])


    def test_engine_is_deterministic_and_finds_impulse(self) -> None:
        df = bars(IMPULSE + [(110, 145)])
        a = ee.candidates(df, "4h")
        b = ee.candidates(df, "4h")
        assert a == b
        assert a["escenarios"], "debería proponer al menos un conteo"
        assert {s["patron"] for s in a["escenarios"]} & {"impulso", "zigzag", "flat", "doble_zigzag"}


    def test_log_scale_for_macro(self) -> None:
        df = bars(IMPULSE)
        assert ee.candidates(df, "1d")["escala"] == "log"
        assert ee.candidates(df, "4h")["escala"] == "lineal"


    def test_propose_context_for_corrective_next(self) -> None:
        pts = [(0, 100), (20, 120), (32, 108), (60, 150)]
        imp = next(r for r in manual(bars(pts), pts, ["1", "2", "3"])["validos"] if r["patron"] == "impulso")
        draft = ee.propose_context("btcusdt", "4h", imp | {"direccion_patron": "alcista"})
        assert draft["bias"] == "long"
        assert draft["poi"]["low"] < draft["poi"]["high"] < 150
        assert approx(draft["invalidation"], 150 - 0.618 * 42)


    # Macro zigzag down: A is a 5-wave impulse, B is an expanding flat a-b-c whose b
    # undercuts A's end (like BTC 2026: (a) 59.8k, b 57.8k, (b) 87.4k).
    # Bars 0-30 only warm up the ATR (the zigzag can't see pivots before it exists).
    NESTED = [(0, 185), (30, 200), (40, 180), (46, 190), (60, 140), (68, 155), (80, 120),
              (92, 150), (104, 113), (122, 162), (134, 136)]

    def test_nested_wave_is_built_from_lower_degree_legs(self) -> None:
        df = bars(self.NESTED)
        res = ee.candidates(df, "4h", max_scenarios=12)
        near = lambda got, want: all(abs(g - w) <= 2 for g, w in zip(got, want)) and len(got) >= len(want)  # noqa: E731
        hits = [s for s in res["escenarios"]
                if near([w["hasta"]["precio"] for w in s["ondas"]], [120, 162])
                and near([s["ondas"][0]["desde"]["precio"]], [200])]
        assert hits, [(s["estructura"], round(s["ondas"][0]["desde"]["precio"]),
                       [round(w["hasta"]["precio"]) for w in s["ondas"]]) for s in res["escenarios"]]
        b = hits[0]["ondas"][1]
        assert b["interna"]["patron"] == "flat" and b["interna"]["estructura"] == "flat_expansivo"
        assert b["subondas"] == 3
        assert near([p["precio"] for p in b["interna"]["puntos"]], [120, 150, 113, 162])

    def test_manual_count_reads_inner_structure(self) -> None:
        df = bars(self.NESTED)
        pts = [(30, 200), (80, 120), (122, 162)]
        res = manual(df, pts, ["A", "B"])
        assert res["internas"][1]["patron"] == "flat"
        assert res["subondas"][1] == 3

    def test_finished_count_keeps_targets_while_last_wave_runs(self) -> None:
        pts = [(30, 200), (80, 120), (122, 162), (134, 136)]
        df = bars(self.NESTED)
        zz = next(r for r in manual(df, pts, ["A", "B", "C"])["validos"] if r["patron"] == "zigzag")
        assert zz["completo"] and zz["ultima_en_curso"]
        assert any(z["onda"].startswith("C") and "en curso" in z["onda"] for z in zz["proyeccion"]["zonas"])


if __name__ == "__main__":
    unittest.main()
