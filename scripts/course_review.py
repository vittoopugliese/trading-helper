"""Offline. Ejecutar desde la raíz con python -m scripts.course_review."""

from __future__ import annotations

import argparse
from contextlib import closing
import sqlite3
import json
import re
from pathlib import Path

import pandas as pd

from agent import atas_feed, backtest, course_rules, market_data
from agent.config import PROJECT_ROOT

# Fragmentos usados. No alcanza con una palabra clave para activar una regla.
REFERENCES = {
    "1.Estructura y Tendencia. [PARTE 1]": "09:56–10:54 · pullback_quieter",
    "1.Estructura y Tendencia. [PARTE 2]": "08:24–08:31 · pattern",
    "1.Estructura y Tendencia. [PARTE 3]": "01:37–01:49 · small_symmetric (tamaño)",
    "1.Estructura y Tendencia. [PARTE 4]": "02:38–02:56 · double_break",
    "2.1 Smart Money, BOS, CHOCH. [Parte 1]": "07:40–08:11 · double_break",
    "2.2 Smart Money, BOS, CHOCH. [Parte 2]": "01:35–01:47 · double_break",
    "2.3 Smart Money, BOS, CHOCH. [Parte 3]": "13:29–13:54 · pattern",
    "2.4 Smart Money - Poi, Cluster y Order Blocks [Parte 1]": "01:15–01:28 · double_break",
    "2.5 Smart Money - Poi, Cluster y Order Blocks [Parte 2]": "00:45–00:56 · zone_check",
    "2.6 Smart Money - Poi, Cluster y Order Blocks [Parte 3]": "13:02–13:37 · small_symmetric",
    "2.7 Smart Money - Oferta, Demanda y Perfil de Volumen. [Parte 1]": "01:03–01:34 · retest",
    "2.8 Smart Money - Oferta, Demanda y Perfil de Volumen. [Parte 2]": "12:41–13:08 · range_poc",
    "2.9 Smart Money - Oferta, Demanda y Perfil de Volumen. [Parte 3]": "01:09–01:30 · touch_range_poc",
    "2.10 Smart Money - Liquidez, Imbalance y Mitigación. [Parte 1]": "00:16–00:32 · retest",
    "2.11 Smart Money - Liquidez, Imbalance y Mitigación. [Parte 2]": "05:41–06:22 · untouched_levels",
    "2.12 Smart Money - Liquidez, Imbalance y Mitigación. [Parte 3]": "03:18–04:04 · zone_check",
    "2.13 Smart Money - Liquidez, Imbalance y Mitigación. [Parte 4]": "00:23–00:56 · zone_check",
    "3.1 Elliot Waves - Impulso Tradicional [Parte 1]": "02:04–03:26 · impulse_check",
    "3.10 Elliot Waves - Expanding Flat": "01:22–02:30 · flat_check",
    "3.11 Elliot Waves - Regular Flat": "03:41–03:50 · flat_check",
    "3.Elliot Waves - WXY Doble Zig Zag [Parte 1]": "01:18–01:46 · zigzag_check",
    "3.Elliot Waves - WXY Doble Zig Zag [Parte 2]": "06:41–07:17 · zigzag_check y pullback_quieter",
    "3.Elliot Waves - WXYXZ Triple Zig Zag": "01:01–01:24 · zigzag_check",
}


def inventory(folder: Path) -> list[dict]:
    inventory_rows = []
    for path in sorted(folder.rglob("*.json")):
        if not path.with_suffix(".txt").exists():
            continue
        row = {"video": path.relative_to(folder).as_posix(), "references": None, "candidates": []}
        try:
            segments = json.loads(path.read_text(encoding="utf-8"))["segments"]
            for segment in segments:
                match = re.search(r"volumen|delta|mecha|cuerpo de vela|ruptura|mitiga|liquidez|imbalance|punto de control"
                                  r"|onda [12345abcxyz]|mínimo|máximo|no puede|regla|fibonacci|triángulo|canal",
                                  segment["text"], re.I)
                if match:
                    seconds = int(segment["start"])
                    row["candidates"].append(f"{seconds//60:02d}:{seconds%60:02d} {match[0].lower()}")
            if path.parent == folder / "CriptoAcademy":
                row["references"] = REFERENCES.get(path.stem)
        except (KeyError, ValueError, TypeError):
            row["error"] = "Revisar JSON"
        inventory_rows.append(row)
    return inventory_rows


def summarize(result: pd.DataFrame) -> dict:
    if result.empty:
        return {"evaluated": 0}
    return {
        "from": result.open_time.min().isoformat(), "to": result.open_time.max().isoformat(),
        "evaluated": len(result), "patterns": result.pattern.value_counts().to_dict(),
        "with_volume_spike": result.loc[result.spike.fillna(False), "pattern"].value_counts().to_dict(),
        "double_break": int(result.double_break.sum()),
        "small_symmetric": int(result.small_symmetric.sum()),
        "retest": int(result.retest.sum()),
        "pullback_quieter": int(result.pullback_quieter.sum()),
    }


def review(symbol: str, tf: str, output: Path) -> dict:
    now = pd.Timestamp.now(tz="UTC")
    # Limitar la memoria para BTC. Los cortes UTC son múltiplos de 5 y 15 minutos.
    with closing(sqlite3.connect(market_data._db_path())) as conn:
        ranges = conn.execute(
            "SELECT min(open_time), max(open_time) FROM klines WHERE symbol=? AND interval=? "
            "GROUP BY open_time / 15552000000 ORDER BY min(open_time)", (symbol, "1m"),
        ).fetchall()
    if not ranges:
        raise ValueError(f"Falta historial de {symbol} en 1m")
    bars = pd.concat([backtest.load_history(symbol, tf, start, end)
                      for start, end in ranges], ignore_index=True)
    result = course_rules.classify(bars, tf, now)
    report = {"symbol": symbol, "tf": tf, "source": "Binance Futures 1m",
              "total_bars": len(bars), "binance": summarize(result),
              "parameters": atas_feed._cfg()}
    atas = course_rules.atas_frame(symbol, tf, -1)
    if not atas.empty:
        atas = atas[(atas.closed == 1) & (atas.exchange == "BinanceFutures")].reset_index(drop=True)
        second = course_rules.classify(atas, tf, now)
        report["atas"] = summarize(second)
        overlap = bars[["open_time", "volume", "taker_buy_base"]].merge(
            atas[["open_time", "volume", "delta"]], on="open_time", suffixes=("", "_atas"))
        delta = 2 * overlap.taker_buy_base - overlap.volume
        equal = (overlap.volume - overlap.volume_atas).abs().lt(.01) & (delta - overlap.delta).abs().lt(.01)
        report["overlap"] = {"bars": len(overlap), "match_volume_and_delta": int(equal.sum()),
                             "mismatch": [d.isoformat() for d in overlap.open_time[~equal]]}
        if not second.empty:
            records = atas.to_dict("records")
            n = int(atas_feed._cfg()["lookback_bars"])
            features = [course_rules.footprint(row.to_dict(), records[i-n:i])
                        for i, row in second.iterrows()]
            report["atas"]["range_profiles"] = sum(f["range_poc"] is not None for f in features)
            report["atas"]["range_poc_touches"] = sum(f["touch_range_poc"] is True for f in features)
            enriched = second[["open_time", "pattern", "volume", "delta", "volume_x", "oi", "vah", "val",
                               "spike", "pullback_quieter", "double_break", "small_symmetric", "retest"]].copy()
            enriched["footprint"] = features
            enriched.to_json(output / "atas.jsonl", orient="records", lines=True, date_format="iso")
            # Conservar ambas lecturas: ATAS puede agrupar precios de forma diferente.
            labels = enriched[["open_time", "pattern"]].rename(columns={"pattern": "atas_pattern"})
            result = result.merge(labels, how="left", on="open_time")
    columns = ["open_time", "open", "high", "low", "close", "floor", "ceiling", "pattern",
               "volume", "volume_x", "spike", "delta", "pullback_quieter", "double_break",
               "small_symmetric", "retest", "atas_pattern"]
    result.filter(items=columns).to_csv(output / "binance.csv", index=False)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="HYPEUSDT", choices=["HYPEUSDT", "BTCUSDT"])
    parser.add_argument("--tf", default="5m", choices=["5m", "15m"])
    parser.add_argument("--inventory-only", action="store_true")
    args = parser.parse_args()
    root = PROJECT_ROOT / "reports/backtests/course"
    root.mkdir(parents=True, exist_ok=True)
    videos = inventory(PROJECT_ROOT / "knowledge_raw/transcripts")
    (root / "videos.json").write_text(json.dumps(videos, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(videos)} transcripciones, {sum(bool(v['references']) for v in videos)} con fragmentos usados.")
    if not args.inventory_only:
        out = root / f"{args.symbol}-{args.tf}"
        out.mkdir(exist_ok=True)
        summary = json.dumps(review(args.symbol, args.tf, out), indent=2, ensure_ascii=False)
        (out / "summary.json").write_text(summary, encoding="utf-8")
        print(summary)
