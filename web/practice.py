"""Una práctica local por día. No publica el repositorio vecino ni carga Firebase."""

from datetime import date
from hashlib import sha256
import json

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
import pandas as pd
import requests

from agent import atas_feed, course_rules, market_data
from agent.config import PROJECT_ROOT

router = APIRouter()
SYMBOL, TF = "HYPEUSDT", "5m"
STEP = market_data.INTERVAL_MS[TF]


@router.get("/hoy")
def today():
    return FileResponse(PROJECT_ROOT / "web/static/hoy.html")


@router.get("/planning/{name}")
def planning_script(name: str):
    path = PROJECT_ROOT.parent / "reformattorio" / "js" / name
    if name not in ("storage.js", "state.js") or not path.is_file():
        raise HTTPException(404, "Reformattorio local no disponible")
    return FileResponse(path, media_type="text/javascript")


def _binance(now: pd.Timestamp, refresh: bool) -> pd.DataFrame:
    if refresh:
        rows = market_data.fetch_klines(SYMBOL, TF, limit=300)
        df = pd.DataFrame([{
            "open_time": pd.to_datetime(r[0], unit="ms", utc=True),
            "open": float(r[1]), "high": float(r[2]), "low": float(r[3]),
            "close": float(r[4]), "volume": float(r[5]), "taker_buy_base": float(r[9]),
        } for r in rows if int(r[6]) < now.timestamp() * 1000])
    else:
        market_data.init_cache_db()
        last = market_data.get_last_open_time(SYMBOL, TF)
        if last is None:
            return pd.DataFrame()
        # La última fila de caché pudo quedar abierta al apagar el cockpit.
        df = market_data.load_cached_klines_df(SYMBOL, TF, last - 3000 * STEP, last - STEP)
    return df


def _case(df: pd.DataFrame, now: pd.Timestamp, source: str, day: date | None) -> dict | None:
    if df.empty:
        return None
    if source == "ATAS":
        df = df[df.closed == 1]
    df = df.sort_values("open_time").reset_index(drop=True)
    readings = course_rules.classify(df, TF, now)
    if day:
        readings = readings[readings.pattern != "ambigua"]
    if readings.empty:
        return None
    if day:
        seed = sha256(day.isoformat().encode()).digest()
        kind = ("ruptura", "barrida", "dentro")[seed[0] % 3]
        pool = readings[readings.pattern.str.startswith(kind)]
        if pool.empty:
            pool = readings
        row = pool.iloc[int.from_bytes(seed[1:5], "big") % len(pool)]
    else:
        row = readings.iloc[-1]
        if row.open_time != df[df.open_time + pd.Timedelta(milliseconds=STEP) <= now].open_time.max():
            return None
    n = int(atas_feed._cfg()["lookback_bars"])
    i = row.name
    chart = df.iloc[i-n:i+1][["open", "high", "low", "close", "volume"]]
    fields = ["open_time", "pattern", "floor", "ceiling", "volume_x", "delta",
              "spike", "pullback_quieter", "double_break", "small_symmetric", "retest"]
    data = json.loads(row[fields].to_json(date_format="iso"))
    data.update(source=source, symbol=SYMBOL, tf=TF, bars=chart.values.tolist(),
                threshold=atas_feed._cfg()["volume_spike_ratio"])
    if source == "ATAS":
        data["footprint"] = course_rules.footprint(row.to_dict(), df.iloc[i-n:i].to_dict("records"))
    return data


@router.get("/api/practice")
def practice(day: date):
    now = pd.Timestamp.now(tz="UTC")
    case = _case(course_rules.atas_frame(SYMBOL, TF, 3000), now, "ATAS", day)
    if case is None:
        case = _case(_binance(now, False), now, "Binance", day)
    if case is None:
        raise HTTPException(404, "Faltan velas cerradas en la caché local. Abrí el cockpit y actualizá HYPEUSDT en 5m.")
    return case


@router.get("/api/practice/latest")
def latest():
    now = pd.Timestamp.now(tz="UTC")
    atas = _case(course_rules.atas_frame(SYMBOL, TF, 100), now, "ATAS", None)
    if atas:
        age = now - pd.Timestamp(atas["open_time"])
        if age < pd.Timedelta(milliseconds=2 * STEP):
            return atas
    try:
        live = _case(_binance(now, True), now, "Binance", None)
    except (requests.RequestException, ValueError, IndexError, TypeError):
        live = None
    if live is None:
        live = _case(_binance(now, False), now, "Binance", None)
    options = [item for item in (atas, live) if item]
    if not options:
        raise HTTPException(404, "Sin datos suficientes para leer el último cierre.")
    return max(options, key=lambda item: item["open_time"])
