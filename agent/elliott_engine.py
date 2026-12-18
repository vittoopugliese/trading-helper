"""Deterministic Elliott wave analysis following Pappe's rulebook.

The numbers come from ``notes/elliott/reglas-pappe.yaml``. The same candles always
give the same scenarios. Nothing here is a forecast: the engine proposes counts,
checks them against the rules, scores them, and projects where the next wave should
end and where the count dies.

Pipeline:
  candles -> ATR zigzag pivot grids at several resolutions -> counts whose waves
  are 1..11 legs of the grid, each multi-leg wave validated as a complete pattern
  one degree lower (nested structure) -> candidate counts (impulse, diagonals, zigzag, flats, triangles, WXY, WXYXZ),
  complete or in progress -> hard rules kill, guides/time/volume/channels score ->
  projection of the next wave and invalidation -> ranked scenarios.

Manual counts (hybrid mode) go through the same checks via ``evaluate_manual``.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd
import yaml

from agent.config import PROJECT_ROOT

RULES_PATH = PROJECT_ROOT / "notes" / "elliott" / "reglas-pappe.yaml"

# Penalties per zone label. "imposible" kills the count like a hard rule.
ZONE_PENALTY = {"comun": 0.0, "poco_comun": -1.0, "raro": -2.0, "peligro": -3.0, "fuera": -3.0}
RARITY_PENALTY = {None: 0.0, "poco_comun": -1.0, "raro": -3.0, "no_preferido": -5.0}
HIDDEN_RARITY = {"raro", "no_preferido"}  # DEC-4
KIND_WEIGHT = {"guia": 1.0, "tiempo": 0.5, "volumen": 0.5, "canal": 0.5}
LEG_BONUS = 1.0  # each wave the count explains; keeps short partial counts from winning by default
SUBCOUNT_PENALTY = -2.0  # internal structure that contradicts the pattern (detection is approximate)
X_DEEP = 0.786  # DEC-1
X_DEEP_PENALTY = -4.0  # DEC-2
FIB_TOL = 0.015  # a ratio this close to a zone edge counts as inside
LOG_TIMEFRAMES = {"1d", "3d", "1w"}  # DEC-3
ATR_PERIOD = 14


# ---------------------------------------------------------------------------
# Rulebook
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _rulebook(mtime: float) -> dict[str, Any]:
    data = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
    index: dict[str, dict[str, Any]] = {}
    rarity: dict[str, str | None] = {}
    for name, block in (data.get("estructuras") or {}).items():
        rarity[name] = block.get("rareza")
        for rule in block.get("reglas") or []:
            index[rule["id"]] = rule | {"estructura": name}
    for rule in (data.get("canales_kennedy") or {}).get("reglas") or []:
        index[rule["id"]] = rule | {"estructura": "canales_kennedy"}
    for rule in data.get("expectativas_reetiquetado") or []:
        index[rule["id"]] = rule | {"tipo": "expect"}
    for rule in data.get("principios") or []:
        index[rule["id"]] = rule | {"tipo": "principio", "regla": rule.get("texto")}
    return {"raw": data, "rules": index, "rarity": rarity}


_RB_STAT = {"at": -1.0, "mtime": 0.0}
RULES_RECHECK_S = 2.0  # look at the YAML's mtime at most this often (edits show up without restart)


def rulebook() -> dict[str, Any]:
    now = time.monotonic()
    if now - _RB_STAT["at"] > RULES_RECHECK_S:
        _RB_STAT["at"], _RB_STAT["mtime"] = now, RULES_PATH.stat().st_mtime
    return _rulebook(_RB_STAT["mtime"])


def rule(rule_id: str) -> dict[str, Any]:
    try:
        return rulebook()["rules"][rule_id]
    except KeyError as exc:
        raise KeyError(f"Regla {rule_id} no está en {RULES_PATH.name}") from exc


def zones(rule_id: str, i: int | None = None) -> dict[str, list[list[float]]]:
    r = rule(rule_id)
    src = r["medidas"][i] if i is not None else r
    return {k: src[k] for k in ("comun", "poco_comun", "raro", "peligro", "imposible") if k in src}


def grade(value: float, zone: dict[str, list[list[float]]]) -> str:
    def inside(ranges: list[list[float]]) -> bool:
        return any(lo - FIB_TOL <= value <= hi + FIB_TOL for lo, hi in ranges)

    if inside(zone.get("imposible", [])):
        return "imposible"
    for label in ("comun", "poco_comun", "raro", "peligro"):
        if inside(zone.get(label, [])):
            return label
    return "fuera"


# ---------------------------------------------------------------------------
# Candles, ATR, pivots
# ---------------------------------------------------------------------------

def atr(df: pd.DataFrame, period: int = ATR_PERIOD) -> np.ndarray:
    high, low, close = (df[c].to_numpy(float) for c in ("high", "low", "close"))
    prev = np.concatenate([[close[0]], close[:-1]])
    tr = np.maximum(high - low, np.maximum(abs(high - prev), abs(low - prev)))
    return pd.Series(tr).ewm(alpha=1 / period, adjust=False, min_periods=period).mean().to_numpy()


@dataclass
class Pivot:
    idx: int
    price: float
    kind: str  # "H" or "L"
    provisional: bool = False


def zigzag(high: np.ndarray, low: np.ndarray, atr_arr: np.ndarray, mult: float,
           start: int = 0, end: int | None = None, seed: Pivot | None = None) -> list[Pivot]:
    """ATR zigzag. Returns confirmed pivots plus the running extreme as provisional."""
    end = len(high) if end is None else end
    pivots: list[Pivot] = []
    if seed is not None:
        pivots.append(seed)
        direction = 1 if seed.kind == "L" else -1
        hi_i = lo_i = seed.idx
    else:
        direction = 0
        hi_i = lo_i = start
    for i in range(start + 1, end):
        a = atr_arr[i]
        if not np.isfinite(a) or a <= 0:
            continue
        reach = mult * a
        if direction == 0:
            if high[i] > high[hi_i]:
                hi_i = i
            if low[i] < low[lo_i]:
                lo_i = i
            if high[hi_i] - low[lo_i] >= reach:
                if lo_i < hi_i:
                    pivots.append(Pivot(lo_i, float(low[lo_i]), "L"))
                    direction, lo_i = 1, hi_i
                else:
                    pivots.append(Pivot(hi_i, float(high[hi_i]), "H"))
                    direction, hi_i = -1, lo_i
        elif direction == 1:
            if high[i] >= high[hi_i]:
                hi_i = i
            elif high[hi_i] - low[i] >= reach:
                pivots.append(Pivot(hi_i, float(high[hi_i]), "H"))
                direction, lo_i = -1, i
        else:
            if low[i] <= low[lo_i]:
                lo_i = i
            elif high[i] - low[lo_i] >= reach:
                pivots.append(Pivot(lo_i, float(low[lo_i]), "L"))
                direction, hi_i = 1, i
    if direction == 1 and (not pivots or hi_i > pivots[-1].idx):
        pivots.append(Pivot(hi_i, float(high[hi_i]), "H", provisional=True))
    elif direction == -1 and (not pivots or lo_i > pivots[-1].idx):
        pivots.append(Pivot(lo_i, float(low[lo_i]), "L", provisional=True))
    return pivots


SUBCOUNT_MAP = {3: 3, 5: 5, 7: 3, 9: 5, 11: 3}


# ---------------------------------------------------------------------------
# Wave geometry in normalized space (pattern always "goes up", optional log scale)
# ---------------------------------------------------------------------------

@dataclass
class Geometry:
    prices: list[float]
    idx: list[int]
    log: bool
    vol_per_bar: list[float | None] = field(default_factory=list)
    vol_tail: list[float | None] = field(default_factory=list)  # max bar / mean bar in the last 25 % of a leg
    sub: list[int | None] = field(default_factory=list)

    def __post_init__(self) -> None:
        t = [math.log(p) if self.log else p for p in self.prices]
        self.direction = 1 if t[1] >= t[0] else -1
        self.q = [(v - t[0]) * self.direction for v in t]
        self.t0 = t[0]

    @property
    def legs(self) -> int:
        return len(self.q) - 1

    def length(self, n: int) -> float:
        return abs(self.q[n] - self.q[n - 1])

    def dur(self, n: int) -> int:
        return max(1, self.idx[n] - self.idx[n - 1])

    def ratio(self, n: int, m: int) -> float:
        base = self.length(m)
        return self.length(n) / base if base > 0 else float("inf")

    def to_price(self, q: float) -> float:
        v = q * self.direction + self.t0
        return math.exp(v) if self.log else v

    def level(self, origin: int, base_from: int, base_to: int, ratio: float, sign: int) -> float:
        """Price at ``origin`` +/- ratio x the (base_from -> base_to) distance, normalized."""
        span = abs(self.q[base_to] - self.q[base_from])
        return self.to_price(self.q[origin] + sign * ratio * span)


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

@dataclass
class Check:
    id: str
    tipo: str
    ok: bool | None
    detalle: str
    label: str | None = None
    valor: float | None = None
    penalty: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        r = rule(self.id) if self.id in rulebook()["rules"] else {}
        return {
            "id": self.id, "tipo": self.tipo, "ok": self.ok, "detalle": self.detalle,
            "zona": self.label, "valor": None if self.valor is None else round(self.valor, 3),
            "penalty": round(self.penalty, 2), "regla": r.get("regla") or r.get("texto"), "cita": r.get("cita"),
        }


class Evaluator:
    def __init__(self, g: Geometry):
        self.g = g
        self.checks: list[Check] = []
        self.dead = False

    def hard(self, rule_id: str, ok: bool, detalle: str) -> None:
        self.checks.append(Check(rule_id, "dura", ok, detalle))
        if not ok:
            self.dead = True

    def zone(self, rule_id: str, value: float, detalle: str, i: int | None = None, kind: str | None = None) -> str:
        r = rule(rule_id)
        tipo = kind or r.get("tipo", "guia")
        label = grade(value, zones(rule_id, i))
        if label == "imposible":
            self.checks.append(Check(rule_id, "dura", False, detalle + " (zona imposible)", label, value))
            self.dead = True
            return label
        base = ZONE_PENALTY[label]
        zone = zones(rule_id, i)
        if label == "fuera" and not (set(zone) - {"comun", "poco_comun"}):
            # Pappe gave the usual value, not a limit: missing it is unusual, not wrong.
            base = ZONE_PENALTY["poco_comun"]
        pen = base * KIND_WEIGHT.get(tipo, 1.0)
        self.checks.append(Check(rule_id, tipo, label in ("comun", "poco_comun"), detalle, label, value, pen))
        return label

    def soft(self, rule_id: str, ok: bool | None, detalle: str, kind: str | None = None, weight: float = 1.0) -> None:
        tipo = kind or rule(rule_id).get("tipo", "guia")
        pen = 0.0 if ok is None else (0.5 if ok else -1.0) * KIND_WEIGHT.get(tipo, 1.0) * weight
        self.checks.append(Check(rule_id, tipo, ok, detalle, penalty=pen))

    def note(self, rule_id: str, detalle: str, penalty: float = 0.0) -> None:
        self.checks.append(Check(rule_id, "expect", None, detalle, penalty=penalty))

    def subcount(self, n: int, expected: tuple[int, ...], label: str) -> None:
        got = self.g.sub[n - 1] if len(self.g.sub) >= n else None
        if got is None:
            return
        ok = got in expected
        self.checks.append(Check("GEN-05", "estructura", ok,
                                 f"{label}: {got} subondas (se esperan {'/'.join(map(str, expected))})",
                                 penalty=0.0 if ok else SUBCOUNT_PENALTY))

    @property
    def penalty(self) -> float:
        return sum(c.penalty for c in self.checks)


def _vol(g: Geometry, n: int) -> float | None:
    return g.vol_per_bar[n - 1] if len(g.vol_per_bar) >= n else None


def _channel_value(g: Geometry, a: int, b: int, through: int, at: int) -> float:
    """Signed distance at point ``at`` from the a-b line, in units of the parallel through ``through``."""
    ia, ib = g.idx[a], g.idx[b]
    slope = (g.q[b] - g.q[a]) / (ib - ia) if ib != ia else 0.0
    line = lambda i: g.q[a] + slope * (i - ia)  # noqa: E731
    width = g.q[through] - line(g.idx[through])
    if width == 0:
        return float("nan")
    return (g.q[at] - line(g.idx[at])) / width


# ---------------------------------------------------------------------------
# Patterns. Each returns (evaluator, subtype). Waves are 1-indexed legs of g.
# ---------------------------------------------------------------------------

LABELS = {
    "impulso": ["1", "2", "3", "4", "5"],
    "diagonal_contractiva": ["1", "2", "3", "4", "5"],
    "diagonal_expansiva": ["1", "2", "3", "4", "5"],
    "zigzag": ["A", "B", "C"],
    "flat": ["A", "B", "C"],
    "triangulo": ["A", "B", "C", "D", "E"],
    "doble_zigzag": ["W", "X", "Y"],
    "triple_zigzag": ["W", "X", "Y", "X", "Z"],
}
# Fewest completed legs before a pattern is proposed. Triangles: not before D (TT2 04:13).
MIN_LEGS = {"impulso": 2, "zigzag": 2, "flat": 2, "doble_zigzag": 2, "triangulo": 4,
            "diagonal_contractiva": 4, "diagonal_expansiva": 4, "triple_zigzag": 5}


def eval_impulse(g: Geometry) -> tuple[Evaluator, str]:
    e, k = Evaluator(g), g.legs
    L = g.length
    sub = "impulso"
    if k >= 2:
        e.hard("IMP-D1", g.q[2] > g.q[0], "la 2 no supera el origen de la 1")
        e.zone("IMP-G1" if k < 3 or L(1) <= L(3) else "E1-G1", g.ratio(2, 1), "retroceso de la 2")
        e.zone("IMP-T1", g.dur(2) / g.dur(1), "tiempo de la 2 / tiempo de la 1")
        e.subcount(1, (5,), "onda 1")
        e.subcount(2, (3,), "onda 2")
    if k >= 3:
        if L(3) < L(1):
            sub = "impulso_1_extendida"
            e.note("E1-D1", "la 3 es menor que la 1: solo vale como impulso con 1 extendida")
        else:
            e.hard("IMP-D5", L(3) > L(1), "la 3 supera el 1:1 de la 1")
            e.zone("IMP-G2", g.ratio(3, 1), "extensión de la 3")
        e.subcount(3, (5,), "onda 3")
        v1, v3 = _vol(g, 1), _vol(g, 3)
        if v1 and v3:
            e.soft("IMP-V1", v3 > v1, f"volumen por vela 3/1 = {v3 / v1:.2f}")
    if k >= 4:
        e.hard("IMP-D3", g.q[4] > g.q[1], "la 4 no entra en el territorio de la 1")
        e.hard("IMP-D4", g.ratio(4, 3) < 0.618, "la 4 no toca el 0.618 de la 3")
        if sub == "impulso_1_extendida":
            e.zone("E1-G2", g.ratio(4, 3), "retroceso de la 4 (1 extendida)")
        else:
            e.zone("IMP-G3", g.ratio(4, 3), "retroceso de la 4")
        e.zone("IMP-T2", g.dur(4) / g.dur(2), "tiempo de la 4 / tiempo de la 2")
        e.subcount(4, (3,), "onda 4")
        e.soft("KEN-1", 0.0 < _channel_value(g, 0, 2, 1, 4) < 1.0 and _channel_value(g, 0, 2, 1, 3) > 1.0,
               "la 3 sale del canal base y la 4 vuelve adentro sin tocar la banda opuesta")
        e.soft("KEN-2", _channel_value(g, 1, 3, 2, 4) > 1.0, "la 4 sale del trend channel")
    if k >= 5:
        if sub == "impulso_1_extendida":
            e.hard("E1-D1", L(1) > L(3) > L(5), "1 > 3 > 5")
            e.zone("E1-G3", g.ratio(5, 1), "la 5 proyectando la 1")
        elif L(5) > L(3):
            sub = "impulso_5_extendida"
            # The 4 is measured by the extended-5 rule instead of the generic one.
            e.checks = [c for c in e.checks if c.id != "IMP-G3"]
            e.hard("E5-D1", L(5) > L(3) > L(1), "5 > 3 > 1")
            e.zone("E5-G1", g.ratio(4, 3), "retroceso de la 4 (5 extendida)")
            e.zone("E5-G2", L(5) / abs(g.q[3] - g.q[0]), "la 5 contra inicio 1 -> fin 3")
        else:
            e.hard("IMP-D2", L(3) > min(L(1), L(5)), "la 3 no es la más corta")
            e.zone("IMP-G4", L(5) / abs(g.q[3] - g.q[0]), "la 5 contra inicio 1 -> fin 3", i=0)
        e.zone("IMP-T3", g.dur(5) / g.dur(1), "tiempo de la 5 / tiempo de la 1")
        e.subcount(5, (5,), "onda 5")
        v3, v5 = _vol(g, 3), _vol(g, 5)
        if v3 and v5 and sub != "impulso_5_extendida":
            e.soft("IMP-V1", v5 < v3, f"divergencia: volumen por vela 5/3 = {v5 / v3:.2f}")
        mid = _channel_value(g, 2, 4, 3, 5)
        e.soft("KEN-3", mid >= 0.5, f"la 5 termina en la mitad superior del end channel ({mid:.2f})")
    return e, sub


def _eval_diagonal(g: Geometry, expanding: bool) -> tuple[Evaluator, str]:
    e, L, k = Evaluator(g), g.length, g.legs
    e.note("DC-D1", "solo vale en ondas 1, A (inicial) o 5, C (final)")
    e.hard("IMP-D1", g.q[2] > g.q[0], "la 2 no supera el origen de la 1")
    for n in (2, 4):
        e.subcount(n, (3,), f"onda {n}")
    if expanding:
        e.hard("DE-D1", L(4) > L(2) and g.q[4] > g.q[0], "la 4 es mayor que la 2 y no rompe el origen")
        e.zone("DE-G1", g.ratio(2, 1), "retroceso de la 2")
        e.zone("DE-G1", g.ratio(4, 3), "retroceso de la 4")
        if k >= 5:
            e.hard("DE-D2", L(5) > L(3), "la 5 es mayor que la 3")
            e.zone("DE-G2", g.ratio(5, 3), "la 5 contra la 3")
    else:
        e.hard("DC-D5", g.q[4] <= g.q[1], "la 4 entra en el territorio de la 1 (overlap)")
        e.zone("DC-G2", g.ratio(3, 1), "la 3 contra la 1")
        e.zone("DC-G3", g.ratio(2, 1), "retroceso de la 2", i=0)
        e.zone("DC-G3", g.ratio(4, 3), "retroceso de la 4", i=1)
        if k >= 5:
            e.hard("DC-D4", L(5) < L(3), "la 5 es menor que la 3")
            e.soft("DC-T1", g.dur(3) <= g.dur(1) and g.dur(5) <= g.dur(3), "cada impulso tarda menos que el anterior")
            v1, v3, v5 = _vol(g, 1), _vol(g, 3), _vol(g, 5)
            if v1 and v3 and v5:
                e.soft("DC-V1", v1 > v3 > v5, "volumen decreciente por impulso")
    subs = [g.sub[n - 1] if len(g.sub) >= n else None for n in (1, 3, 5)]
    if all(s == 5 for s in subs):
        e.note("DC-X2", "5-3-5-3-5: mirar si no es un 1-2 anidado", penalty=-1.0)
    return e, "diagonal_expansiva" if expanding else "diagonal_contractiva"


def eval_diag_contracting(g: Geometry) -> tuple[Evaluator, str]:
    return _eval_diagonal(g, expanding=False)


def eval_diag_expanding(g: Geometry) -> tuple[Evaluator, str]:
    return _eval_diagonal(g, expanding=True)


def eval_zigzag(g: Geometry) -> tuple[Evaluator, str]:
    e, k = Evaluator(g), g.legs
    e.subcount(1, (5,), "onda A")
    if k >= 2:
        e.hard("ZZ-D2", g.ratio(2, 1) < 1.0, "B no supera el origen de A")
        e.zone("ZZ-G1", g.ratio(2, 1), "retroceso de B")
        e.zone("ZZ-T1", g.dur(2) / g.dur(1), "tiempo de B / tiempo de A")
        e.subcount(2, (3,), "onda B")
        if g.ratio(2, 1) >= 0.786 - FIB_TOL:
            e.note("EXP-B2", "B profunda: si esto era una 2, contarlo como B (viene C)")
        if abs(g.ratio(2, 1) - 0.382) <= 0.05:
            e.note("EXP-B1", "B completada en 0.382: más probable B que 2")
    if k >= 3:
        e.zone("ZZ-G2", g.ratio(3, 1), "C proyectando A desde B")
        e.zone("ZZ-T2", g.dur(3) / g.dur(1), "tiempo de C / tiempo de A")
        e.subcount(3, (5,), "onda C")
        ch = _channel_value(g, 0, 2, 1, 3)
        e.soft("ZZ-G4", 0.886 - FIB_TOL <= ch <= 1.0 + 0.05, f"C en el canal de Pappe = {ch:.3f} (0.886–1.0)")
        if len(g.vol_tail) >= 3 and g.vol_tail[2]:
            e.soft("ZZ-V1", g.vol_tail[2] >= 1.5, f"pico de volumen al final de C (x{g.vol_tail[2]:.2f})")
    return e, "zigzag"


def eval_flat(g: Geometry) -> tuple[Evaluator, str]:
    e, k = Evaluator(g), g.legs
    e.subcount(1, (3,), "onda A")
    rb = g.ratio(2, 1) if k >= 2 else None
    sub = "flat"
    if rb is not None:
        e.subcount(2, (3,), "onda B")
        e.zone("FL-T1", g.dur(2) / g.dur(1), "tiempo de B / tiempo de A", i=0)
        if rb < 0.886 - FIB_TOL:
            e.hard("RF-G1", False, f"B retrocede {rb:.3f}: zona de zigzag, no de flat")
        elif rb <= 1.05 + FIB_TOL:
            sub = "flat_regular"
            e.zone("RF-G1", rb, "retroceso de B (regular)")
        else:
            sub = "flat_expansivo"
            e.zone("EF-G1", rb, "retroceso de B (expansivo o running)")
    if k >= 3:
        e.subcount(3, (5,), "onda C")
        # Normalized: A goes up q0 -> q1, B comes back to q2, C goes up again. C takes A's end if q3 > q1.
        took = g.q[3] > g.q[1]
        c_ext = g.length(3) / g.length(1)
        if sub == "flat_regular":
            e.hard("RF-D1", took, "C toma el extremo de A")
            e.zone("RF-G2", c_ext, "C proyectando A desde B")
        elif sub == "flat_expansivo" and took:
            e.hard("EF-D1", True, "B supera el origen de A y C supera el extremo de A")
            e.zone("EF-G2", c_ext, "C proyectando A desde B", i=0)
        elif sub == "flat_expansivo":
            sub = "flat_running"
            e.hard("RN-D1", True, "B supera el origen de A y C no toma el extremo de A")
            e.zone("RN-G1", rb, "retroceso de B (running)")
            e.zone("RN-G2", g.ratio(3, 2), "C contra B", i=0)
        dur_ab = g.dur(1) + g.dur(2)
        e.zone("FL-T1", g.dur(3) / dur_ab, "tiempo de C / tiempo de A+B", i=1)
        if len(g.vol_tail) >= 3 and g.vol_tail[2]:
            e.soft("FL-V1", g.vol_tail[2] >= 1.5, f"pico de volumen al final de C (x{g.vol_tail[2]:.2f})")
    return e, sub


def eval_triangle(g: Geometry) -> tuple[Evaluator, str]:
    e, k = Evaluator(g), g.legs
    sub = "triangulo"
    rb = g.ratio(2, 1)
    if rb > 1.0:
        sub = "triangulo_running"
        e.zone("TRN-D1", rb, "B supera el origen de A")
    for n in range(1, k + 1):
        e.subcount(n, (3,), f"onda {LABELS['triangulo'][n - 1]}")
    expanding = k >= 3 and all(g.length(n) > g.length(n - 1) for n in range(2, k + 1))
    if expanding:
        sub = "triangulo_expansivo"
        for n in range(2, k + 1):
            e.zone("TE-D1", g.ratio(n, n - 1), f"onda {LABELS['triangulo'][n - 1]} contra la anterior")
        return e, sub
    # Contracting: C not beyond A's end, D not beyond B's end, E not beyond C's end.
    for n in range(3, k + 1):
        prime_end = g.q[n - 2]
        ok = (g.q[n] <= prime_end) if n % 2 == 1 else (g.q[n] >= prime_end)
        e.hard("TR-D3", ok, f"{LABELS['triangulo'][n - 1]} respeta el extremo de {LABELS['triangulo'][n - 3]}")
    for n in range(2 if sub == "triangulo" else 3, min(k, 4) + 1):
        e.zone("TR-G1", g.ratio(n, n - 1), f"retroceso de {LABELS['triangulo'][n - 1]}")
    flat_side = [g.q[2], g.q[4]] if k >= 4 else []
    if flat_side and abs(flat_side[0] - flat_side[1]) <= 0.03 * g.length(1):
        sub = "triangulo_barrera" if sub == "triangulo" else sub
        e.note("TB-D1", "B y D en el mismo nivel: lado de barrera (doble suelo)")
    for n in range(3, min(k, 4) + 1):
        e.zone("TR-T1", g.dur(n) / g.dur(n - 1), f"tiempo {LABELS['triangulo'][n - 1]} / anterior", i=0)
    if k >= 5:
        e.zone("TR-G2", g.ratio(5, 4), "E contra D")
        e.zone("TR-T1", g.dur(5) / g.dur(4), "tiempo de E / D", i=1)
    vols = [_vol(g, n) for n in range(1, k + 1)]
    if all(vols):
        e.soft("TR-V1", vols[-1] < vols[0], "volumen decreciente")
    return e, sub


def eval_double_zigzag(g: Geometry) -> tuple[Evaluator, str]:
    e, k = Evaluator(g), g.legs
    e.subcount(1, (3,), "onda W")
    if k >= 2:
        rx = g.ratio(2, 1)
        e.hard("ZZ-D2", rx < 1.0, "X no supera el origen de W")
        e.zone("WXY-G1", rx, "retroceso de X sobre W")
        e.zone("WXY-T1", g.dur(2) / g.dur(1), "tiempo de X / W", i=1)
        if rx >= X_DEEP - FIB_TOL:
            e.note("WXY-X1", f"X retrocede {rx:.3f} (>= 0.786): en Y buscar flat o triángulo, no otro zigzag")
    if k >= 3:
        e.hard("WXY-D2", g.q[3] > g.q[1], "Y supera el extremo de W")
        e.zone("WXY-G2", g.ratio(3, 1), "Y proyectando W desde X")
        e.zone("WXY-T1", g.dur(3) / g.dur(1), "tiempo de Y / W", i=0)
        e.subcount(3, (3,), "onda Y")
        y_sub = g.sub[2] if len(g.sub) >= 3 else None
        if g.ratio(2, 1) >= X_DEEP - FIB_TOL and y_sub in (3, None):
            e.note("WXY-X1", "X profunda y Y parece zigzag: penalización fuerte (DEC-2)", penalty=X_DEEP_PENALTY)
    return e, "doble_zigzag"


def eval_triple_zigzag(g: Geometry) -> tuple[Evaluator, str]:
    e = Evaluator(g)
    for n in (1, 3, 5):
        e.subcount(n, (3,), f"onda {LABELS['triple_zigzag'][n - 1]}")
    for n in (2, 4):
        rx = g.ratio(n, n - 1)
        e.hard("ZZ-D2", rx < 1.0, f"la X {n // 2} no supera el origen")
        e.zone("WXY-G1", rx, f"retroceso de la X {n // 2}")
        if rx >= X_DEEP - FIB_TOL:
            e.note("WXZ-D1", "X >= 0.786 con otro zigzag después (DEC-2)", penalty=X_DEEP_PENALTY)
    e.hard("WXY-D2", g.q[3] > g.q[1] and g.q[5] > g.q[3], "Y y Z superan el extremo previo")
    e.zone("WXZ-G1", g.length(5) / g.length(1), "Z proyectando W")
    e.soft("WXZ-T1", 0.5 <= g.dur(4) / g.dur(2) <= 2.0, "las dos X duran parecido")
    return e, "triple_zigzag"


EVALUATORS: dict[str, Callable[[Geometry], tuple[Evaluator, str]]] = {
    "impulso": eval_impulse,
    "diagonal_contractiva": eval_diag_contracting,
    "diagonal_expansiva": eval_diag_expanding,
    "zigzag": eval_zigzag,
    "flat": eval_flat,
    "triangulo": eval_triangle,
    "doble_zigzag": eval_double_zigzag,
    "triple_zigzag": eval_triple_zigzag,
}


# ---------------------------------------------------------------------------
# Projection of the next wave
# ---------------------------------------------------------------------------

def _zone(g: Geometry, label: str, origin: int, base: tuple[int, int], lo: float, hi: float,
          sign: int, rule_id: str, nota: str = "") -> dict[str, Any]:
    a = g.level(origin, base[0], base[1], lo, sign)
    b = g.level(origin, base[0], base[1], hi, sign)
    return {"onda": label, "desde": round(min(a, b), 8), "hasta": round(max(a, b), 8),
            "fib": [lo, hi], "regla": rule_id, "cita": rule(rule_id).get("cita"), "nota": nota}


def project(pattern: str, sub: str, g: Geometry, notes: list[Check]) -> dict[str, Any]:
    """Next wave label, target zones, invalidation price and what to expect."""
    k = g.legs
    labels = LABELS[pattern]
    out: dict[str, Any] = {"siguiente": None, "zonas": [], "invalidacion": None, "esperar": []}
    p = g.to_price
    up = g.direction  # direction of the pattern's first leg

    def inval(q: float, rule_id: str, texto: str) -> None:
        out["invalidacion"] = {"precio": round(p(q), 8), "regla": rule_id, "texto": texto,
                               "cita": rule(rule_id).get("cita")}

    if k >= len(labels):
        out["siguiente"] = "corrección" if pattern.startswith(("impulso", "diagonal")) else "reanuda la tendencia mayor"
        out["direccion"] = "long" if up < 0 else "short"
        rid = "GEN-02" if pattern.startswith(("impulso", "diagonal")) else "TR-X1" if pattern == "triangulo" else "EXP-C3"
        if pattern.startswith("diagonal"):
            rid = "DC-X1"
        out["esperar"].append(rule(rid).get("regla") or rule(rid).get("texto"))
        inval(g.q[k], rid, f"si supera {p(g.q[k]):.6g} la onda {labels[-1]} sigue extendiéndose")
        return out

    nxt = labels[k]
    out["siguiente"] = nxt
    moves_with = (k % 2 == 0)  # legs 1,3,5 go with the pattern
    out["direccion"] = ("long" if up > 0 else "short") if moves_with else ("short" if up > 0 else "long")
    if pattern == "triangulo":
        out["direccion"] = "lateral"

    if pattern == "impulso":
        if k == 1:
            z = zones("IMP-G1")
            out["zonas"].append(_zone(g, "2", 1, (0, 1), *z["comun"][0], -1, "IMP-G1", "área común"))
            out["zonas"].append(_zone(g, "2 (peligro: probable B)", 1, (0, 1), 0.786, 0.886, -1, "EXP-B2"))
            inval(g.q[0], "IMP-D1", "la 2 no puede superar el origen de la 1")
        elif k == 2:
            out["zonas"].append(_zone(g, "3", 2, (0, 1), 1.618, 2.618, 1, "IMP-G2", "mínimo 1.0"))
            inval(g.q[0], "IMP-D1", "por debajo del origen de la 1 no hay impulso")
        elif k == 3:
            rid = "E1-G2" if sub == "impulso_1_extendida" else "IMP-G3"
            lo, hi = zones(rid)["comun"][0]
            out["zonas"].append(_zone(g, "4", 3, (2, 3), lo, hi, -1, rid, "área común"))
            dead = max(g.q[3] - 0.618 * g.length(3), g.q[1])
            inval(dead, "IMP-D4", "la 4 no toca el 0.618 de la 3 ni entra en la 1")
            out["esperar"].append(rule("IMP-A1")["regla"])
            out["esperar"].append(rule("EXP-W4")["regla"])
        elif k == 4:
            base = abs(g.q[3] - g.q[0])
            q4 = g.q[4]
            m1 = [q4 + r * base for r in (0.618, 0.786)]
            m2 = [q4 + r * g.length(4) for r in (1.236, 1.618)]
            m3 = [q4 + r * g.length(1) for r in (1.0, 1.236)]
            lo = max(min(m1), min(m2), min(m3))
            hi = min(max(m1), max(m2), max(m3))
            if lo > hi:  # no triple overlap: show the full spread of the three methods
                lo, hi = min(m1 + m2 + m3), max(m1 + m2 + m3)
            out["zonas"].append({"onda": "5", "desde": round(min(p(lo), p(hi)), 8), "hasta": round(max(p(lo), p(hi)), 8),
                                 "fib": "confluencia de 3 métodos", "regla": "IMP-G4", "cita": rule("IMP-G4")["cita"],
                                 "nota": "contar 5 subondas dentro de la 5"})
            dead = max(g.q[3] - 0.618 * g.length(3), g.q[1])
            inval(dead, "IMP-D4", "si cae al 0.618 de la 3 o entra en la 1, no era 4")
            out["esperar"].append(rule("KEN-3")["regla"])
    elif pattern == "zigzag":
        if k == 1:
            out["zonas"].append(_zone(g, "B", 1, (0, 1), 0.382, 0.382, -1, "ZZ-G1", "el más típico de B"))
            out["zonas"].append(_zone(g, "B", 1, (0, 1), 0.5, 0.786, -1, "ZZ-G1", "vale donde completa 3 ondas"))
            inval(g.q[0], "ZZ-D2", "si B supera el origen de A, no es zigzag (mirar flat)")
        elif k == 2:
            out["zonas"].append(_zone(g, "C", 2, (0, 1), 1.0, 1.236, 1, "ZZ-G2", "área común"))
            out["zonas"].append(_zone(g, "C (pensar onda 3)", 2, (0, 1), 1.618, 1.618, 1, "EXP-C3"))
            inval(g.q[0], "ZZ-D2", "si supera el origen de A, B se convierte en flat")
            out["esperar"].append(rule("EXP-C3")["regla"])
    elif pattern == "flat":
        if k == 2:
            if sub == "flat_regular":
                out["zonas"].append(_zone(g, "C", 2, (0, 1), 1.0, 1.236, 1, "RF-G2", "tiene que tomar el extremo de A"))
            else:
                out["zonas"].append(_zone(g, "C (expansivo)", 2, (0, 1), 1.618, 1.618, 1, "EF-G2", "confluencia con el 1.618 de B"))
                out["zonas"].append(_zone(g, "C (running)", 2, (1, 2), 0.5, 0.786, 1, "RN-G2", "sin tomar el extremo de A"))
            inval(g.q[1] - 1.618 * g.length(1), "EF-G1", "B más allá del 1.618 de A: pensar otra estructura")
            out["esperar"].append(rule("RN-X1")["regla"])
    elif pattern == "doble_zigzag":
        if k == 2:
            deep = g.ratio(2, 1) >= X_DEEP - FIB_TOL
            lo, hi = (0.618, 1.0) if deep else (1.0, 1.236)
            out["zonas"].append(_zone(g, "Y", 2, (0, 1), lo, hi, 1, "WXY-G2",
                                      "X profunda: Y en flat o triángulo" if deep else "área común"))
            inval(g.q[0], "ZZ-D2", "si X supera el origen de W, no es doble zigzag")
            if deep:
                out["esperar"].append(rule("WXY-X1")["regla"])
    elif pattern == "triangulo":
        if k == 4:
            out["zonas"].append(_zone(g, "E (sobrepasa la línea)", 4, (3, 4), 0.618, 0.886, -1, "TR-G2"))
            out["zonas"].append(_zone(g, "E (corta)", 4, (3, 4), 0.45, 0.55, -1, "TR-G2"))
            inval(g.q[2], "TR-D3", "la E no puede superar el extremo de C")
            out["esperar"].append(rule("TR-X1")["regla"])
    elif pattern.startswith("diagonal") and k == 4:
        if pattern.endswith("contractiva"):
            out["zonas"].append(_zone(g, "5", 4, (2, 3), 0.786, 1.0, 1, "DC-D4", "0.786–1.0 de la 3, sin tocar el 1:1"))
            inval(g.q[4] + g.length(3), "DC-D4", "si la 5 llega al 1:1 de la 3, no es diagonal contractiva")
        else:
            out["zonas"].append(_zone(g, "5", 4, (2, 3), 1.0, 1.618, 1, "DE-G2", "la 5 tiene que superar a la 3"))
            inval(g.q[2], "DE-D1", "la 4 no rompe el extremo de la 2")
        out["esperar"].append(rule("DC-X1")["regla"])
    for c in notes:
        if c.tipo == "expect" and c.detalle and c.detalle not in out["esperar"]:
            out["esperar"].append(c.detalle)
    return out


# ---------------------------------------------------------------------------
# Scenario search
# ---------------------------------------------------------------------------

def _geometry(df: pd.DataFrame, pts: list[Pivot], log: bool, sub: list[int | None]) -> Geometry:
    vol = df["volume"].to_numpy(float)
    per_bar, tail = [], []
    for a, b in zip(pts, pts[1:]):
        seg = vol[a.idx + 1:b.idx + 1]
        per_bar.append(float(seg.mean()) if len(seg) else None)
        if len(seg) >= 4:
            n = max(1, len(seg) // 4)
            tail.append(float(seg[-n:].max() / seg.mean()) if seg.mean() > 0 else None)
        else:
            tail.append(None)
    return Geometry([p.price for p in pts], [p.idx for p in pts], log, per_bar, tail, sub)


def _shape_ok(g: Geometry) -> bool:
    """Every leg has length and reverses the previous one."""
    if any(g.length(n) <= 0 for n in range(1, g.legs + 1)):
        return False
    return not any((g.q[n] - g.q[n - 1]) * (g.q[n - 1] - g.q[n - 2]) >= 0 for n in range(2, g.legs + 1))


# ---------------------------------------------------------------------------
# Nested structure: a wave of one degree is 3 or 5 waves of the degree below.
# ---------------------------------------------------------------------------

MOTIVE = {"impulso", "diagonal_contractiva", "diagonal_expansiva"}
INNER_PATTERNS = {3: ("zigzag", "flat", "doble_zigzag"),
                  5: ("impulso", "diagonal_contractiva", "diagonal_expansiva", "triangulo", "triple_zigzag")}
INNER_LABELS = {
    "impulso": ["i", "ii", "iii", "iv", "v"],
    "diagonal_contractiva": ["i", "ii", "iii", "iv", "v"],
    "diagonal_expansiva": ["i", "ii", "iii", "iv", "v"],
    "zigzag": ["a", "b", "c"],
    "flat": ["a", "b", "c"],
    "triangulo": ["a", "b", "c", "d", "e"],
    "doble_zigzag": ["w", "x", "y"],
    "triple_zigzag": ["w", "x", "y", "x", "z"],
}
MAX_GROUP = 11  # most lower-degree legs folded into one wave
INNER_WEIGHT = 0.25  # share of the inner structure's penalties that reaches the outer count
SUB_CONFIRM_BONUS = 0.5  # inner structure measured on real pivots and matching what the rule expects
AMBIGUOUS_GAP = 0.5  # motive and corrective readings this close: no subcount claimed
SEARCH_DEGREES = (1.0, 2.0, 3.0, 5.0)  # ATR multiples of the pivot grid the counts are built on
END_WINDOW = 3  # a count may end at any of the last pivots whose extreme still holds
ORIGIN_BONUS = 1.0  # the count starts at the extreme of at least as many bars before it as it lasts


@lru_cache(maxsize=None)
def _compositions(n: int, k: int) -> tuple[tuple[int, ...], ...]:
    """Ways to split n legs into k groups of odd size (each group is one wave)."""
    if k == 1:
        return ((n,),) if n % 2 == 1 and n <= MAX_GROUP else ()
    out = []
    for first in range(1, min(n - (k - 1), MAX_GROUP) + 1, 2):
        for rest in _compositions(n - first, k - 1):
            out.append((first,) + rest)
    return tuple(out)


class Structurer:
    """Finds the best inner structure of a leg, on the pivot grid or inside the leg."""

    def __init__(self, df: pd.DataFrame, log: bool):
        self.df = df
        self.log = log
        self.high = df["high"].to_numpy(float)
        self.low = df["low"].to_numpy(float)
        self.atr = atr(df)
        self._group: dict[tuple, dict[str, Any] | None] = {}
        self._local: dict[tuple, dict[str, Any] | None] = {}

    def end_ok(self, a: Pivot, b: Pivot) -> bool:
        """``b`` is the extreme of the leg a -> b (a wave ends at its extreme)."""
        if b.price > a.price:
            return float(self.high[a.idx + 1:b.idx + 1].max()) <= b.price + 1e-12
        return float(self.low[a.idx + 1:b.idx + 1].min()) >= b.price - 1e-12

    def start_ok(self, a: Pivot, b: Pivot) -> bool:
        """``a`` is the extreme of the leg a -> b (a count starts at an extreme)."""
        if b.price > a.price:
            return float(self.low[a.idx:b.idx + 1].min()) >= a.price - 1e-12
        return float(self.high[a.idx:b.idx + 1].max()) <= a.price + 1e-12

    def group(self, pivs: list[Pivot], i: int, j: int, key: Any) -> dict[str, Any] | None:
        """Best complete pattern for the legs pivs[i] -> pivs[j] (odd count >= 3)."""
        ck = (key, i, j)
        if ck in self._group:
            return self._group[ck]
        n = j - i
        found = []
        for k in (3, 5):
            for comp in _compositions(n, k):
                cut = [i]
                for c in comp:
                    cut.append(cut[-1] + c)
                pts = [pivs[x] for x in cut]
                if not all(self.end_ok(a, b) for a, b in zip(pts, pts[1:])):
                    continue
                sub = [SUBCOUNT_MAP.get(c) if c > 1 else None for c in comp]
                g = _geometry(self.df, pts, self.log, sub)
                if not _shape_ok(g):
                    continue
                for pattern in INNER_PATTERNS[k]:
                    if pattern in ("doble_zigzag", "triple_zigzag") and any(comp[x] == 1 for x in range(0, k, 2)):
                        continue  # W, Y, Z are zigzags themselves: one leg can't be one
                    ev, subtype = EVALUATORS[pattern](g)
                    if ev.dead:
                        continue
                    score = ev.penalty + RARITY_PENALTY.get(rulebook()["rarity"].get(subtype), 0.0)
                    found.append((score, pattern, subtype, pts, comp))
        result = self._pick(found)
        self._group[ck] = result
        return result

    def local(self, a: Pivot, b: Pivot) -> dict[str, Any] | None:
        """Inner structure of a single leg, from a zigzag scaled to the leg itself."""
        ck = (a.idx, b.idx, a.price, b.price)
        if ck in self._local:
            return self._local[ck]
        result = None
        span = self.atr[a.idx:b.idx + 1]
        local_atr = float(np.nanmedian(span)) if b.idx - a.idx >= 3 else float("nan")
        if np.isfinite(local_atr) and local_atr > 0:
            leg_atr = abs(b.price - a.price) / local_atr
            seen = set()
            for div in (5.0, 3.5, 7.0, 9.0):
                mult = max(0.8, leg_atr / div)
                sub = zigzag(self.high, self.low, self.atr, mult, start=a.idx, end=b.idx + 1,
                             seed=Pivot(a.idx, a.price, a.kind))
                inner = [p for p in sub[1:] if a.idx < p.idx < b.idx and not p.provisional]
                if inner and inner[-1].kind == b.kind:
                    inner = inner[:-1]
                pts = [a] + inner + [b]
                n = len(pts) - 1
                sig = tuple(p.idx for p in pts)
                if n < 3 or n % 2 == 0 or n > MAX_GROUP or sig in seen:
                    continue
                seen.add(sig)
                result = self.group(pts, 0, n, ("local",) + sig)
                if result is not None:
                    break
        self._local[ck] = result
        return result

    def _pick(self, found: list) -> dict[str, Any] | None:
        if not found:
            return None
        found.sort(key=lambda f: (-f[0], f[1]))
        score, pattern, subtype, pts, comp = found[0]
        motive = pattern in MOTIVE
        alt = next((f for f in found[1:] if (f[1] in MOTIVE) != motive), None)
        ambiguous = alt is not None and score - alt[0] < AMBIGUOUS_GAP
        times = self.df["open_time"]
        return {
            "tipo": None if ambiguous else (5 if motive else 3),
            "patron": pattern,
            "estructura": subtype,
            "score": round(score, 2),
            "alternativa": alt[2] if alt is not None else None,
            "etiquetas": INNER_LABELS[pattern],
            "puntos": [{"t": times.iloc[p.idx].isoformat(), "precio": p.price} for p in pts],
        }


def _inner_for(st: Structurer, pivs: list[Pivot], cut: list[int], key: Any) -> list[dict[str, Any] | None] | None:
    """Inner structure of each wave of a count. None if a multi-leg wave has no valid structure."""
    out = []
    for a, b in zip(cut, cut[1:]):
        if b - a == 1:
            out.append(st.local(pivs[a], pivs[b]))
        else:
            inner = st.group(pivs, a, b, key)
            if inner is None:
                return None
            out.append(inner)
    return out


def _scenario(pattern: str, df: pd.DataFrame, pts: list[Pivot], log: bool,
              inner: list[dict[str, Any] | None], degree: float | None,
              full: bool = True) -> dict[str, Any] | None:
    """Score a count. ``full=False`` skips the report (checks, projection) for the search."""
    sub = [x["tipo"] if x else None for x in inner]
    g = _geometry(df, pts, log, sub)
    if not _shape_ok(g):
        return None
    ev, subtype = EVALUATORS[pattern](g)
    if ev.dead:
        return None
    rarity = rulebook()["rarity"].get(subtype)
    confirmed = sum(1 for c in ev.checks if c.id == "GEN-05" and c.ok)
    inner_pen = sum(x["score"] for x in inner if x)
    major = _major_origin(df, pts)
    score = (ev.penalty + RARITY_PENALTY.get(rarity, 0.0) + LEG_BONUS * g.legs
             + SUB_CONFIRM_BONUS * confirmed + INNER_WEIGHT * inner_pen + (ORIGIN_BONUS if major else 0.0))
    if not full:
        return {"patron": pattern, "estructura": subtype, "rareza": rarity, "score": round(score, 2),
                "grado_atr": degree, "_pts": pts, "_inner": inner}
    labels = LABELS[pattern]
    times = df["open_time"]
    waves = []
    for n, (a, b) in enumerate(zip(pts, pts[1:]), start=1):
        waves.append({"onda": labels[n - 1], "desde": {"t": times.iloc[a.idx].isoformat(), "precio": a.price},
                      "hasta": {"t": times.iloc[b.idx].isoformat(), "precio": b.price,
                                "provisional": b.provisional},
                      "subondas": sub[n - 1],
                      "interna": inner[n - 1]})
    end = pts[-1]
    if end.price > pts[-2].price:  # last wave goes up: still open while nothing trades above its end
        after = df["high"].iloc[end.idx + 1:]
        last_open = after.empty or float(after.max()) <= end.price
    else:
        after = df["low"].iloc[end.idx + 1:]
        last_open = after.empty or float(after.min()) >= end.price
    proj = project(pattern, subtype, g, ev.checks)
    if g.legs >= len(labels) and last_open and g.legs >= 2:
        # The last wave may still be running: keep its targets on the chart.
        prev = _geometry(df, pts[:-1], log, sub[:-1])
        before = project(pattern, subtype, prev, [])
        for z in before["zonas"]:
            proj["zonas"].append(z | {"onda": f"{z['onda']} (en curso)"})
        done = proj["invalidacion"]
        proj["siguiente"] = f"{labels[-1]} en curso; después {proj['siguiente']}"
        proj["direccion"] = "long" if pts[-1].price > pts[-2].price else "short"
        if before["invalidacion"]:
            proj["invalidacion"] = before["invalidacion"]  # what kills the count while the last wave runs
        proj["esperar"].insert(0, f"la {labels[-1]} puede no haber terminado: su extremo sigue sin romperse"
                               + (f"; confirma su fin recién cuando el precio se aleja de {done['precio']:.6g}" if done else ""))
    return {
        "patron": pattern,
        "estructura": subtype,
        "rareza": rarity,
        "grado_atr": degree,
        "escala": "log" if log else "lineal",
        "direccion_patron": "alcista" if g.direction > 0 else "bajista",
        "completo": g.legs >= len(labels),
        "ultima_en_curso": last_open,
        "origen_mayor": major,
        "ondas": waves,
        "score": round(score, 2),
        "checks": [c.to_dict() for c in ev.checks],
        "proyeccion": proj,
    }


def _major_origin(df: pd.DataFrame, pts: list[Pivot]) -> bool:
    """Origin is the high (or low) of the span before it at least as long as the count."""
    a, z = pts[0], pts[-1]
    back = max(0, a.idx - (z.idx - a.idx))
    if pts[1].price > a.price:
        return float(df["low"].iloc[back:z.idx + 1].min()) >= a.price - 1e-12
    return float(df["high"].iloc[back:z.idx + 1].max()) <= a.price + 1e-12


def _end_candidates(st: Structurer, pivs: list[Pivot]) -> list[int]:
    """Last pivots a count may end at: the running extreme, and recent pivots still unbroken."""
    n = len(pivs)
    out = []
    for e in range(n - 1, max(-1, n - 1 - END_WINDOW), -1):
        p = pivs[e]
        after_hi = st.high[p.idx + 1:]
        after_lo = st.low[p.idx + 1:]
        if e == n - 1:
            out.append(e)
        elif p.kind == "H" and (len(after_hi) == 0 or after_hi.max() <= p.price):
            out.append(e)
        elif p.kind == "L" and (len(after_lo) == 0 or after_lo.min() >= p.price):
            out.append(e)
    return out


def _search(st: Structurer, pivs: list[Pivot], degree: float, found: dict[tuple, dict[str, Any]]) -> None:
    """Every count of 2..5 waves, each wave made of 1..MAX_GROUP legs of the grid, ending recently."""
    max_waves = max(len(v) for v in LABELS.values())
    key = ("grid", degree)

    def evaluate(cut: list[int]) -> None:
        pts = [pivs[x] for x in cut]
        inner = _inner_for(st, pivs, cut, key)
        if inner is None:
            return
        legs = len(cut) - 1
        for pattern, labels in LABELS.items():
            if not MIN_LEGS[pattern] <= legs <= len(labels):
                continue
            sc = _scenario(pattern, st.df, pts, st.log, inner, degree, full=False)
            if sc is None:
                continue
            k = (pattern, sc["estructura"], tuple(p.idx for p in pts))
            if k not in found or found[k]["score"] < sc["score"]:
                found[k] = sc

    def extend(cut: list[int]) -> None:
        head = pivs[cut[0]]
        for size in range(1, MAX_GROUP + 1, 2):
            s = cut[0] - size
            if s < 0:
                break
            start = pivs[s]
            if (head.kind == "H") != (head.price > start.price):
                continue  # a high below the start (or a low above it) is not the end of this leg
            if not st.end_ok(start, head):
                break  # an earlier start only adds bars, the end stops being the extreme
            new = [s] + cut
            if len(new) >= 3 and st.start_ok(start, pivs[new[1]]):
                evaluate(new)
            if len(new) - 1 < max_waves:
                extend(new)

    for e in _end_candidates(st, pivs):
        extend([e])


def candidates(df: pd.DataFrame, timeframe: str, degrees: tuple[float, ...] = SEARCH_DEGREES,
               max_scenarios: int = 6) -> dict[str, Any]:
    """Rank every count the rules allow over the most recent pivots, waves nested in waves."""
    if len(df) < ATR_PERIOD * 3:
        raise ValueError("Pocas velas para analizar")
    df = df.reset_index(drop=True)
    log = timeframe in LOG_TIMEFRAMES
    st = Structurer(df, log)
    found: dict[tuple, dict[str, Any]] = {}
    pivots_by_degree: dict[float, list[Pivot]] = {}
    for mult in degrees:
        pivs = zigzag(st.high, st.low, st.atr, mult)
        pivots_by_degree[mult] = pivs
        if len(pivs) >= 3:
            _search(st, pivs, mult, found)
    ranked = sorted(found.values(), key=lambda s: (-s["score"], s["patron"], s["grado_atr"] or 0,
                                                   s["_pts"][0].idx))
    simple = [s for s in ranked if s["rareza"] not in HIDDEN_RARITY]
    hidden = len(ranked) - len(simple)
    pool = simple if simple else ranked  # DEC-4
    # Same points read as different patterns: one card, the other readings listed under it.
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for s in pool:
        groups.setdefault(tuple(p.idx for p in s["_pts"]), []).append(s)
    shown = []
    for members in groups.values():
        if len(shown) >= max_scenarios:
            break
        best = members[0]
        sc = _scenario(best["patron"], df, best["_pts"], log, best["_inner"], best["grado_atr"])
        sc["otras_lecturas"] = [{"patron": m["patron"], "estructura": m["estructura"], "score": m["score"],
                                 "etiquetas": LABELS[m["patron"]][:len(m["_pts"]) - 1]}
                                for m in members[1:] if m["estructura"] != best["estructura"]]
        shown.append(sc)
    last = df.iloc[-1]
    return {
        "timeframe": timeframe,
        "escala": "log" if log else "lineal",
        "velas": len(df),
        "ultimo": {"t": last["open_time"].isoformat(), "close": float(last["close"])},
        "escenarios": shown,
        "ocultos_raros": hidden if simple else 0,
        "pivotes": {str(m): [{"t": df["open_time"].iloc[p.idx].isoformat(), "precio": p.price, "tipo": p.kind,
                              "provisional": p.provisional} for p in pv[-12:]]
                    for m, pv in pivots_by_degree.items()},
    }


# ---------------------------------------------------------------------------
# Candles for the macro view
# ---------------------------------------------------------------------------

TIMEFRAMES = ("1w", "3d", "1d", "4h", "1h")
RESAMPLED = {"1w": "W-MON", "3d": "72h"}  # built from 1d candles
MAX_BARS = 1500


def load_candles(symbol: str, timeframe: str, refresh: bool = True) -> tuple[pd.DataFrame, str]:
    """Binance Futures candles. Refreshes the last 1500 bars; falls back to the cache offline.

    1w (Monday open, like Binance) and 3d (anchored at 1970-01-01, like TradingView) are built from 1d. Returns (candles, source note).
    """
    from agent import market_data as md

    if timeframe not in TIMEFRAMES:
        raise ValueError(f"Temporalidad no soportada: {timeframe}")
    base = "1d" if timeframe in RESAMPLED else timeframe
    note = "binance"
    if refresh:
        try:
            md.save_klines(symbol, base, md.fetch_klines(symbol, base, limit=MAX_BARS))
        except Exception as exc:  # network down: analyze what's cached, say so
            note = f"cache (sin red: {type(exc).__name__})"
    else:
        note = "cache"
    df = md.load_cached_klines_df(symbol, base)
    if df.empty:
        raise ValueError(f"Sin velas de {symbol} {base} en cache")
    if timeframe in RESAMPLED:
        extra = {"origin": "epoch"} if timeframe == "3d" else {}
        agg = df.set_index("open_time").resample(RESAMPLED[timeframe], label="left", closed="left", **extra).agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        df = agg.dropna(subset=["open"]).reset_index()
    return df.tail(MAX_BARS).reset_index(drop=True), note


# ---------------------------------------------------------------------------
# Manual counts (hybrid mode)
# ---------------------------------------------------------------------------

SNAP_BARS = 2  # a manual point moves to the true high/low at most this many bars away

PATTERN_BY_LABELS = {
    ("1", "2", "3", "4", "5"): ["impulso", "diagonal_contractiva", "diagonal_expansiva"],
    ("A", "B", "C"): ["zigzag", "flat"],
    ("A", "B", "C", "D", "E"): ["triangulo"],
    ("W", "X", "Y"): ["doble_zigzag"],
    ("W", "X", "Y", "X", "Z"): ["triple_zigzag"],
}


def evaluate_manual(df: pd.DataFrame, timeframe: str, points: list[dict[str, Any]],
                    labels: list[str]) -> dict[str, Any]:
    """Check a count drawn by the user. ``points`` = origin + one point per labeled wave."""
    if len(points) != len(labels) + 1 or len(labels) < 1:
        raise ValueError("Se espera el origen y un punto por onda etiquetada")
    df = df.reset_index(drop=True)
    times = pd.to_datetime(df["open_time"], utc=True)
    pts: list[Pivot] = []
    for pt in points:
        t = pd.Timestamp(pt["t"])
        t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
        idx = int(np.clip(times.searchsorted(t, side="right") - 1, 0, len(df) - 1))
        pts.append(Pivot(idx, float(pt["precio"]), "H"))
    if any(b.idx <= a.idx for a, b in zip(pts, pts[1:])):
        raise ValueError("Los puntos tienen que estar en orden de tiempo y en velas distintas")
    for a, b in zip(pts, pts[1:]):
        b.kind = "H" if b.price > a.price else "L"
    pts[0].kind = "L" if pts[1].price > pts[0].price else "H"
    # The inner structure is measured from where the market really turned: each point moved to
    # the true high/low a couple of bars around it. The count itself keeps the user's prices.
    hi_arr, lo_arr = df["high"].to_numpy(float), df["low"].to_numpy(float)
    snapped: list[Pivot] = []
    for n, p in enumerate(pts):
        lo_i = max(0, p.idx - SNAP_BARS, pts[n - 1].idx + 1 if n else 0)
        hi_i = min(len(df) - 1, p.idx + SNAP_BARS, pts[n + 1].idx - 1 if n + 1 < len(pts) else len(df) - 1)
        window = range(lo_i, hi_i + 1)
        if p.kind == "H":
            i = max(window, key=lambda j: (hi_arr[j], -abs(j - p.idx)))
            snapped.append(Pivot(i, float(hi_arr[i]), "H"))
        else:
            i = min(window, key=lambda j: (lo_arr[j], abs(j - p.idx)))
            snapped.append(Pivot(i, float(lo_arr[i]), "L"))
    log = timeframe in LOG_TIMEFRAMES
    st = Structurer(df, log)
    inner = [st.local(a, b) for a, b in zip(snapped, snapped[1:])]
    sub = [x["tipo"] if x else None for x in inner]
    key = next((k for k in PATTERN_BY_LABELS if tuple(labels) == k[:len(labels)]), None)
    if key is None:
        raise ValueError(f"Etiquetas no reconocidas: {labels}")
    results, rejected = [], []
    for pattern in PATTERN_BY_LABELS[key]:
        if len(labels) < MIN_LEGS[pattern] and pattern not in ("triangulo",):
            continue
        sc = _scenario(pattern, df, pts, log, inner, None)
        if sc is not None:
            sc["valido"] = True
            results.append(sc)
            continue
        g = _geometry(df, pts, log, sub)
        ev, subtype = EVALUATORS[pattern](g)
        rejected.append({"patron": pattern, "estructura": subtype, "valido": False,
                         "checks": [c.to_dict() for c in ev.checks]})
    results.sort(key=lambda r: -r["score"])
    return {"timeframe": timeframe, "escala": "log" if log else "lineal", "subondas": sub,
            "internas": inner, "validos": results, "rechazados": rejected}


# ---------------------------------------------------------------------------
# Context proposal (the user approves it before anything uses it)
# ---------------------------------------------------------------------------

def propose_context(symbol: str, timeframe: str, scenario: dict[str, Any]) -> dict[str, Any]:
    proj = scenario.get("proyeccion") or {}
    zonas = proj.get("zonas") or []
    nxt = proj.get("siguiente")
    corrective_next = nxt in {"2", "4", "B", "X", "E"} or (nxt == "corrección")
    bias = proj.get("direccion") if proj.get("direccion") in ("long", "short") else "none"
    draft: dict[str, Any] = {
        "symbol": symbol.upper(),
        "wave": f"{scenario.get('estructura')} {scenario.get('direccion_patron')} · próxima {nxt} ({timeframe})",
        "trade_type": "swing",
        "invalidation": (proj.get("invalidacion") or {}).get("precio"),
        "notes": "Propuesto por el motor Elliott (reglas-pappe.yaml). Revisar antes de aplicar. "
                 + "; ".join(f"{c['id']}" for c in scenario.get("checks", []) if c.get("ok") is False),
    }
    if corrective_next and zonas:
        z = zonas[0]
        draft["poi"] = {"low": z["desde"], "high": z["hasta"]}
        # After a correction the trade goes against the correction's direction.
        draft["bias"] = {"long": "short", "short": "long"}.get(bias, "none")
    else:
        draft["bias"] = bias
        if zonas:
            draft["targets"] = sorted({zonas[0]["desde"], zonas[0]["hasta"]})
    return draft
