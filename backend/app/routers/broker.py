import logging
from typing import Literal, Optional
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.core.database import local_db
from app.services.coach_service import auto_order_sync
from app.services.market_feed import market_feed, UpstoxBrokerAdapter
from app.services.notification_service import notification_service
from app.services.paper_trading_service import paper_engine
from app.services.risk_engine import risk_engine
from app.services.upstox_service import NSE_EQUITY_CATALOG, upstox_client

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Broker Feed (Upstox) & Personal Alerts"])


class UpstoxTokenPayload(BaseModel):
    access_token: str = Field(..., min_length=10, description="Upstox API v2 Bearer Access Token")
    user_name: Optional[str] = Field(default="Upstox Trader")
    switch_to_live: bool = Field(default=True, description="Immediately switch active market feed to Upstox")


class BrokerSwitchPayload(BaseModel):
    provider: Literal["mock", "upstox"]


class NotificationPrefsPayload(BaseModel):
    macos_enabled: Optional[bool] = None
    telegram_enabled: Optional[bool] = None


class WatchlistAddPayload(BaseModel):
    symbol: str = Field(..., min_length=2, max_length=24, description="NSE stock symbol (e.g. RELIANCE, HDFCBANK)")
    instrument_key: Optional[str] = Field(default=None, description="Optional Upstox key (auto-resolved for popular NSE stocks)")
    base_price: Optional[float] = Field(default=None, gt=0, description="Optional reference price for offline simulator")


class AutoSyncPrefsPayload(BaseModel):
    enabled: Optional[bool] = None
    interval_seconds: Optional[int] = Field(default=None, ge=10, le=300)


@router.get("/api/v1/broker/status")
async def get_broker_status():
    """Returns active market feed provider, Upstox OAuth status, auto-sync state, and notification settings."""
    is_fallback = isinstance(market_feed.adapter, UpstoxBrokerAdapter) and market_feed.adapter.using_fallback
    last_error = market_feed.adapter.last_error if isinstance(market_feed.adapter, UpstoxBrokerAdapter) else None
    transport = market_feed.adapter.feed_transport if isinstance(market_feed.adapter, UpstoxBrokerAdapter) else "simulator"
    return {
        "active_provider": market_feed.active_provider,
        "feed_transport": transport,
        "using_fallback_mock": is_fallback,
        "last_feed_error": last_error,
        "upstox": upstox_client.get_connection_info(),
        "notifications": notification_service.get_status(),
        "auto_order_sync": auto_order_sync.get_status(),
    }


@router.get("/api/v1/broker/upstox/login-url")
async def get_upstox_login_url():
    """Returns the Upstox OAuth2 authorization dialog URL for 1-click daily login."""
    try:
        return {
            "login_url": upstox_client.get_login_url(),
            "redirect_uri": upstox_client.get_connection_info()["redirect_uri"],
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/api/v1/auth/upstox/callback")
async def upstox_oauth_callback(
    code: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
):
    """
    OAuth2 redirect target matching UPSTOX_REDIRECT_URI.
    Exchanges authorization code for daily Upstox access token, persists locally in SQLite,
    switches market feed to live Upstox, and redirects back to the dashboard.
    """
    if error or not code:
        return RedirectResponse(url=f"/?upstox=error&reason={error or 'missing_code'}")
    try:
        await upstox_client.exchange_code_for_token(code)
        await market_feed.switch_provider("upstox")
        return RedirectResponse(url="/?upstox=connected")
    except Exception as exc:
        logger.error(f"Upstox OAuth callback failed: {exc}")
        return RedirectResponse(url="/?upstox=error")


@router.post("/api/v1/broker/upstox/token")
async def set_upstox_manual_token(payload: UpstoxTokenPayload):
    """Saves a manually generated Upstox v2 Access Token in local SQLite and optionally switches to live feed."""
    try:
        upstox_client.set_access_token(
            access_token=payload.access_token,
            user_name=payload.user_name,
        )
        if payload.switch_to_live:
            await market_feed.switch_provider("upstox")
        return {
            "status": "connected",
            "active_provider": market_feed.active_provider,
            "upstox": upstox_client.get_connection_info(),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/api/v1/broker/switch")
async def switch_broker_provider(payload: BrokerSwitchPayload):
    """Hot-swaps active feed between Live Upstox NSE and Mock 24/7 Simulator without restarting."""
    try:
        active = await market_feed.switch_provider(payload.provider)
        return {
            "status": "switched",
            "active_provider": active,
            "upstox": upstox_client.get_connection_info(),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/api/v1/broker/upstox/sync-orders")
async def sync_upstox_real_orders(
    user_id: str = Query("trader_default", description="Trader ID")
):
    """
    Read-only sync: pulls today's completed real Upstox orders into Risk Guardian
    so over-leveraging, revenge trading, and drawdown rules monitor real executions.
    """
    if not upstox_client.is_authenticated:
        raise HTTPException(status_code=400, detail="Upstox is not connected. Authenticate first.")
    try:
        orders = await upstox_client.fetch_completed_orders()
        alerts_triggered = []
        for order in orders:
            alert = await risk_engine.record_trade(order, user_id=user_id)
            if alert:
                alerts_triggered.append(alert.alert_type)
        return {
            "status": "synced",
            "new_orders_imported": len(orders),
            "alerts_triggered": alerts_triggered,
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Upstox order sync failed: {exc}")


@router.post("/api/v1/broker/upstox/disconnect")
async def disconnect_upstox():
    """Clears stored Upstox token and reverts cleanly to the Mock Simulator feed."""
    upstox_client.disconnect()
    if market_feed.active_provider == "upstox":
        await market_feed.switch_provider("mock")
    return {
        "status": "disconnected",
        "active_provider": market_feed.active_provider,
    }


@router.patch("/api/v1/broker/notifications")
async def update_notification_preferences(payload: NotificationPrefsPayload):
    """Updates personal macOS / Telegram notification toggles."""
    return notification_service.update_preferences(
        macos_enabled=payload.macos_enabled,
        telegram_enabled=payload.telegram_enabled,
    )


@router.post("/api/v1/broker/notifications/test")
async def send_test_notification():
    """Sends a test alert across enabled personal notification channels."""
    channels = await notification_service.notify(
        title="TradeSense AI Test Alert",
        message="Personal tilt & live paper-trading notifications are active!",
        subtitle="System Check",
    )
    return {
        "status": "sent",
        "channels": channels,
        "preferences": notification_service.get_status(),
    }


@router.patch("/api/v1/broker/auto-sync")
async def configure_auto_order_sync(payload: AutoSyncPrefsPayload):
    """Toggles hands-free periodic syncing of completed real Upstox orders into Risk Guardian."""
    return auto_order_sync.configure(
        enabled=payload.enabled,
        interval_seconds=payload.interval_seconds,
    )


@router.get("/api/v1/broker/watchlist")
async def get_custom_watchlist():
    """Returns custom NSE equity watchlist (with live LTPs) and popular NSE stock catalog."""
    saved = local_db.load_watchlist()
    items = []
    for row in saved:
        sym = row["symbol"]
        ltp = paper_engine.latest_prices.get(sym, row["base_price"])
        items.append({**row, "ltp": round(float(ltp), 2)})
    return {
        "items": items,
        "catalog": [
            {"symbol": k, **v} for k, v in NSE_EQUITY_CATALOG.items()
        ],
    }


@router.post("/api/v1/broker/watchlist")
async def add_watchlist_symbol(payload: WatchlistAddPayload):
    """Adds an NSE stock to the local SQLite watchlist and enables live streaming + paper trading."""
    sym = payload.symbol.upper().strip()
    catalog_entry = NSE_EQUITY_CATALOG.get(sym)
    inst_key = payload.instrument_key or (catalog_entry["instrument_key"] if catalog_entry else None)
    if not inst_key:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown symbol '{sym}'. Provide an Upstox instrument_key (e.g. NSE_EQ|INE...) or choose from the NSE catalog.",
        )
    base_price = payload.base_price or (catalog_entry["base_price"] if catalog_entry else 1000.0)
    local_db.upsert_watchlist_item(sym, inst_key, base_price)
    paper_engine.latest_prices[sym] = float(base_price)
    market_feed.refresh_watchlist()
    return {
        "status": "added",
        "symbol": sym,
        "instrument_key": inst_key,
        "base_price": base_price,
    }


@router.delete("/api/v1/broker/watchlist/{symbol}")
async def remove_watchlist_symbol(symbol: str):
    """Removes an NSE stock from the custom watchlist."""
    removed = local_db.delete_watchlist_item(symbol)
    if not removed:
        raise HTTPException(status_code=404, detail=f"Symbol '{symbol}' not found in watchlist.")
    market_feed.refresh_watchlist()
    return {"status": "removed", "symbol": symbol.upper().strip()}
