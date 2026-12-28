import logging
from typing import Literal, Optional
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.services.market_feed import market_feed, UpstoxBrokerAdapter
from app.services.notification_service import notification_service
from app.services.risk_engine import risk_engine
from app.services.upstox_service import upstox_client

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


@router.get("/api/v1/broker/status")
async def get_broker_status():
    """Returns active market feed provider, Upstox OAuth status, fallback state, and notification settings."""
    is_fallback = isinstance(market_feed.adapter, UpstoxBrokerAdapter) and market_feed.adapter.using_fallback
    last_error = market_feed.adapter.last_error if isinstance(market_feed.adapter, UpstoxBrokerAdapter) else None
    return {
        "active_provider": market_feed.active_provider,
        "using_fallback_mock": is_fallback,
        "last_feed_error": last_error,
        "upstox": upstox_client.get_connection_info(),
        "notifications": notification_service.get_status(),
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
