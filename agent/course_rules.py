"""Reglas de práctica de CriptoAcademy. No intervienen en el score ni en el watcher."""

from __future__ import annotations

from collections import defaultdict
from math import isclose
from typing import Any

import numpy as np
import pandas as pd

from agent import atas_feed, market_data


def classify(bars: pd.DataFrame, tf: str, now: pd.Timestamp) -> pd.DataFrame:
    """Clasificar al cierre. open_time es UTC. Usar una sola fuente por serie."""
    cfg = atas_feed._cfg()
    n = int(cfg["lookback_bars"])
    step = pd.Timedelta(milliseconds=market_data.INTERVAL_MS[tf])
    df = bars.sort_values("open_time").copy()
    df = df[df.open_time + step <= now]
    if "closed" in df:
        df = df[df.closed == 1]
    df = df[~df.open_time.duplicated(keep=False)].reset_index(drop=True)
    if "taker_buy_base" in df:
        df["delta"] = 2 * df.taker_buy_base - df.volume

    # Una vela inválida o faltante interrumpe la ventana hasta recompletarla.
    finite = np.isfinite(df[["open", "high", "low", "close", "volume"]]).all(axis=1)
    valid = (finite & (df.volume >= 0) & (df.high >= df[["open", "close"]].max(axis=1))
             & (df.low <= df[["open", "close"]].min(axis=1)))
    continuous = df.open_time.diff().eq(step).rolling(n).sum().eq(n)
    ready = continuous & valid.rolling(n + 1).sum().eq(n + 1)
    df["ceiling"] = df.high.shift().rolling(n).max()
    df["floor"] = df.low.shift().rolling(n).min()
    mean = df.volume.shift().rolling(n).mean()
    df["volume_x"] = df.volume / mean.where(mean > 0)
    df["spike"] = df.volume_x.ge(cfg["volume_spike_ratio"]).astype("boolean").where(mean > 0)

    # 2.3, 13:29–13:54. Extremos móviles como aproximación al nivel dibujado.
    inside = df.open.between(df.floor, df.ceiling)
    above, below = df.high > df.ceiling, df.low < df.floor
    back = (df.close < df.ceiling) & (df.close > df.floor)
    df["pattern"] = np.select(
        [~inside | (above & below), df.close > df.ceiling, df.close < df.floor,
         above & back, below & back, above | below],
        ["ambigua", "ruptura_alta", "ruptura_baja", "barrida_alta", "barrida_baja", "ambigua"],
        default="dentro",
    )

    # Estructura 1, 09:56–10:54. Dos tramos contiguos de cinco velas.
    leg = df.close - df.open.shift(4)
    volume5 = df.volume.rolling(5).mean()
    df["pullback_quieter"] = (
        (leg * leg.shift(5) < 0) & (leg.abs() < leg.shift(5).abs()) & (volume5 < volume5.shift(5))
    ).astype("boolean").where(valid.rolling(10).sum().eq(10) & df.open_time.diff().eq(step).rolling(9).sum().eq(9))
    # 2.4, 01:15. Dos rupturas separadas por un retroceso dentro del rango.
    up, down = df.pattern.eq("ruptura_alta"), df.pattern.eq("ruptura_baja")
    middle = df.pattern.shift().eq("dentro")
    df["double_break"] = (ready.shift(2, fill_value=False) & middle & (
        (up & up.shift(2, fill_value=False) & (df.close.shift() < df.close.shift(2))) |
        (down & down.shift(2, fill_value=False) & (df.close.shift() > df.close.shift(2)))
    ))
    # 2.6, 13:02. Solo morfología, no alcanza para identificar un bloque.
    height = df.high - df.low
    parts = pd.concat([df.high - df[["open", "close"]].max(axis=1), (df.close - df.open).abs(),
                       df[["open", "close"]].min(axis=1) - df.low], axis=1)
    df["small_symmetric"] = ((height > 0) & (height < height.shift().rolling(n).median())
                             & ((parts.max(axis=1) - parts.min(axis=1)) <= height * 0.15))
    # 2.7, 01:03. Versión restrictiva: vuelve en la vela inmediata y respeta el nivel.
    df["retest"] = ready.shift(fill_value=False) & (
        (up.shift(fill_value=False) & (df.low <= df.ceiling.shift()) & (df.close > df.ceiling.shift())) |
        (down.shift(fill_value=False) & (df.high >= df.floor.shift()) & (df.close < df.floor.shift()))
    )
    return df[ready].copy()


def atas_frame(symbol: str, tf: str, limit: int) -> pd.DataFrame:
    rows = atas_feed.load_bars(symbol, tf, limit)
    df = pd.DataFrame(rows)
    if rows:
        df["open_time"] = pd.to_datetime(df.ts, utc=True)
    return df


def range_poc(bars: list[dict[str, Any]]) -> float | None:
    """2.8, 12:41–13:08. Perfil del tramo seleccionado, sin interpolar precios."""
    volumes = defaultdict(float)
    if len({(row.get("exchange"), row.get("tick_size")) for row in bars}) != 1:
        return None
    for row in bars:
        levels = atas_feed._levels(row)
        if not row.get("closed") or not levels or row.get("volume") is None:
            return None
        total = sum(bid + ask for _, bid, ask in levels)
        if not isclose(total, row["volume"], abs_tol=1e-6):
            return None
        for price, bid, ask in levels:
            volumes[price] += bid + ask
    if not volumes or max(volumes.values()) <= 0:
        return None
    # Ante empate, elegir el precio menor independientemente del orden de llegada.
    return max(volumes, key=lambda price: (round(volumes[price], 8), -price))


def untouched_levels(side: str, pivots: list[tuple[int, float]], extremes: list[float]) -> list[float]:
    """2.11. Pivotes anotados, con índices desde cero, que no se volvieron a tocar."""
    if side not in ("low", "high"):
        raise ValueError("side debe ser low o high")
    if not np.isfinite(extremes).all():
        raise ValueError("Serie incompleta")
    result = []
    for i, level in pivots:
        if not 0 <= i < len(extremes) or extremes[i] != level:
            raise ValueError("El pivote no corresponde a la serie")
        if all((v > level if side == "low" else v < level) for v in extremes[i+1:]):
            result.append(level)
    return result


def flat_check(subwaves: list[int], a_triangle: bool | None) -> bool | None:
    """3.10 y 3.11. Solo estructura interna. No decide la variante por Fibonacci."""
    if len(subwaves) != 3:
        raise ValueError("Se esperan los conteos de A, B y C")
    if subwaves != [3, 3, 5] or a_triangle:
        return False
    return True if a_triangle is False else None


def impulse_check(points: list[float | None]) -> dict[str, bool] | None:
    """3.1. Comprobar seis pivotes manuales de un impulso tradicional ya terminado."""
    if len(points) != 6:
        raise ValueError("Se esperan el origen y los finales de 1, 2, 3, 4 y 5")
    if None in points:
        return None
    if not np.isfinite(points).all():
        raise ValueError("Precio no finito")
    p = np.array(points, dtype=float)
    p *= 1 if p[1] > p[0] else -1
    legs = np.diff(p)
    return {
        "alternating": bool((legs[::2] > 0).all() and (legs[1::2] < 0).all()),
        "holds_origin": bool(p[2] > p[0]),
        "wave4_outside_wave1": bool(p[4] > p[1]),
        "wave3_not_shortest": bool(legs[2] >= min(legs[0], legs[4])),
    }


def zigzag_check(legs: list[str | None]) -> bool | None:
    """Elliott. Validar etiquetas internas de W-X-Y o W-X-Y-X-Z, sin contar ondas."""
    if len(legs) not in (3, 5):
        raise ValueError("Se esperan W, X, Y o W, X, Y, X, Z")
    if any(label and label.upper() != "ABC" for label in legs[::2]):
        return False
    return True if all(legs) else None


def zone_check(side: str, zones: dict[str, tuple[float, float]], unmitigated: bool | None) -> bool | None:
    """2.12 y 2.13. Requiere intervalos marcados manualmente, no infiere órdenes."""
    if side not in ("long", "short"):
        raise ValueError("side debe ser long o short")
    required = ("poi", "cluster", "block", "liquidity", "imbalance")
    if unmitigated is None or any(key not in zones for key in required):
        return None
    if any(not np.isfinite([lo, hi]).all() or lo > hi for lo, hi in zones.values()):
        raise ValueError("Intervalo inválido")
    poi, cluster, block, liquidity, imbalance = (zones[k] for k in required)
    nested = poi[0] <= cluster[0] <= block[0] <= block[1] <= cluster[1] <= poi[1]
    outside = (poi[1] < min(liquidity[0], imbalance[0]) if side == "long"
               else poi[0] > max(liquidity[1], imbalance[1]))
    return unmitigated and nested and outside


def footprint(bar: dict[str, Any], history: list[dict[str, Any]]) -> dict[str, Any]:
    feats = atas_feed.bar_features(bar, history[-1] if history else None)
    poc = range_poc(history)
    return {key: feats.get(key) for key in (
        "poc", "absorption_low", "absorption_high", "oi_change", "stacked_buy", "stacked_sell"
    )} | {"signals": atas_feed.long_short_signals(feats), "range_poc": poc,
          "touch_range_poc": None if poc is None else bar["low"] <= poc <= bar["high"]}
