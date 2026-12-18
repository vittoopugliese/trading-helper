"""Blind review endpoints for the Elliott 1-2 backtest."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from agent import elliott_engine, elliott_review

router = APIRouter(prefix="/api/elliott")


class ReviewDecision(BaseModel):
    candidate_id: str
    decision: str
    count_label: str | None = None
    confidence: int | None = Field(default=None, ge=1, le=3)
    note: str | None = None


@router.get("/review/next")
def review_next() -> dict[str, Any]:
    try:
        return elliott_review.next_candidate()
    except elliott_review.ReviewError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/review/decide")
def review_decide(body: ReviewDecision) -> dict[str, Any]:
    try:
        return elliott_review.decide(body.candidate_id, body.decision, body.count_label, body.confidence, body.note)
    except elliott_review.ReviewError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/review/stats")
def review_stats() -> dict[str, Any]:
    try:
        return elliott_review.stats()
    except elliott_review.ReviewError as exc:
        raise HTTPException(404, str(exc)) from exc


# ---------------------------------------------------------------------------
# Motor Elliott (reglas-pappe.yaml). Propone, no escribe el contexto: eso lo hace
# el usuario con PUT /api/context/{symbol} después de revisar la propuesta.
# ---------------------------------------------------------------------------

class ManualCount(BaseModel):
    symbol: str = "BTCUSDT"
    tf: str = "1d"
    labels: list[str]
    points: list[dict[str, Any]]  # origen + un punto por onda: {"t": ISO, "precio": float}


class ProposeBody(BaseModel):
    symbol: str
    tf: str
    scenario: dict[str, Any]


def _candles_payload(df) -> list[dict[str, Any]]:
    return [{"t": int(r.open_time.timestamp()), "o": float(r.open), "h": float(r.high), "l": float(r.low),
             "c": float(r.close), "v": float(r.volume)} for r in df.itertuples()]


@router.get("/engine")
def engine_analyze(symbol: str = "BTCUSDT", tf: str = "1d", refresh: bool = True) -> dict[str, Any]:
    sym = symbol.upper()
    try:
        df, source = elliott_engine.load_candles(sym, tf, refresh)
        result = elliott_engine.candidates(df, tf)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return result | {"symbol": sym, "fuente": source, "velas_ohlc": _candles_payload(df)}


@router.post("/engine/manual")
def engine_manual(body: ManualCount) -> dict[str, Any]:
    sym = body.symbol.upper()
    try:
        df, source = elliott_engine.load_candles(sym, body.tf, refresh=False)
        return elliott_engine.evaluate_manual(df, body.tf, body.points, body.labels) | {"symbol": sym, "fuente": source}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/engine/propose")
def engine_propose(body: ProposeBody) -> dict[str, Any]:
    return elliott_engine.propose_context(body.symbol, body.tf, body.scenario)


@router.get("/engine/rules")
def engine_rules() -> dict[str, Any]:
    return elliott_engine.rulebook()["raw"]
