import logging
from fastapi import APIRouter, HTTPException, Query

from app.schemas.alerts import (
    AlertsListResponse,
    PriceAlertCreate,
    PriceAlertItem,
    PriceAlertUpdate,
)
from app.services.alerts_service import alert_engine
from app.services.market_feed import market_feed
from app.services.paper_trading_service import paper_engine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/alerts", tags=["Personal Price, Indicator & OI Alerts"])


@router.get("", response_model=AlertsListResponse)
async def list_personal_alerts(
    user_id: str = Query("trader_default", description="Trader ID"),
):
    """Returns all saved personal Price, Indicator & Option Chain alerts and recent trigger events."""
    return alert_engine.list_alerts(user_id=user_id)


@router.post("", response_model=PriceAlertItem)
async def create_personal_alert(
    payload: PriceAlertCreate,
    user_id: str = Query("trader_default", description="Trader ID"),
):
    """Creates a persistent local SQLite alert evaluated live on every incoming market tick."""
    return alert_engine.create_alert(payload, user_id=user_id)


@router.patch("/{alert_id}", response_model=PriceAlertItem)
async def update_personal_alert(
    alert_id: str,
    payload: PriceAlertUpdate,
    user_id: str = Query("trader_default", description="Trader ID"),
):
    """Pauses, re-arms (ACTIVE), or updates threshold/note of an existing personal alert."""
    updated = alert_engine.update_alert(alert_id, payload, user_id=user_id)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Alert '{alert_id}' not found.")
    return updated


@router.delete("/{alert_id}")
async def delete_personal_alert(
    alert_id: str,
    user_id: str = Query("trader_default", description="Trader ID"),
):
    """Deletes a personal alert from local SQLite."""
    deleted = alert_engine.delete_alert(alert_id, user_id=user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Alert '{alert_id}' not found.")
    return {"status": "deleted", "alert_id": alert_id}


@router.post("/evaluate-now")
async def evaluate_alerts_snapshot(
    user_id: str = Query("trader_default", description="Trader ID"),
):
    """Immediately evaluates active alerts against the latest cached ticks and option chain."""
    fired = []
    symbols = list(paper_engine.latest_prices.keys())
    for sym in symbols:
        tick = await market_feed.get_latest_tick(sym)
        if tick:
            events = await alert_engine.evaluate_tick(tick, user_id=user_id)
            fired.extend([e.model_dump() for e in events])
    for underlying in ("NIFTY 50", "BANKNIFTY"):
        chain = await market_feed.get_latest_option_chain(underlying)
        if chain:
            events = await alert_engine.evaluate_option_chain(chain, user_id=user_id)
            fired.extend([e.model_dump() for e in events])
    return {"status": "evaluated", "triggered_count": len(fired), "events": fired}
