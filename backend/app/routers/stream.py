import asyncio
import logging
from typing import Dict, List, Optional
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query
from app.services.alerts_service import compute_market_regime
from app.services.market_feed import market_feed
from app.services.paper_trading_service import paper_engine
from app.schemas.alerts import MarketRegimeResponse
from app.schemas.market import TickData, OptionChainSummary, MarketFeedStatus

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/stream", tags=["Market Data Streaming"])


@router.get("/status", response_model=MarketFeedStatus)
async def get_stream_status():
    """Returns telemetry on market feed connectivity, ticks per second, and cache latency."""
    return await market_feed.get_status()


@router.get("/ticks/latest", response_model=Dict[str, Optional[TickData]])
async def get_latest_ticks():
    """
    Sub-50ms endpoint retrieving current index prices directly from Redis/Memorystore.
    """
    symbols = ["NIFTY 50", "BANKNIFTY", "FINNIFTY", "SENSEX"]
    results = {}
    for s in symbols:
        results[s] = await market_feed.get_latest_tick(s)
    return results


@router.get("/option-chain", response_model=OptionChainSummary)
async def get_option_chain_summary(
    underlying: str = Query("NIFTY 50", description="Underlying index (e.g. NIFTY 50, BANKNIFTY)")
):
    """Retrieves the latest Put-Call Ratio (PCR) and ATM implied volatility metrics."""
    return await market_feed.get_latest_option_chain(underlying)


@router.get("/candles")
async def get_live_candle_series(
    symbol: str = Query("NIFTY 50", description="Target index symbol"),
    timeframe_seconds: int = Query(60, ge=5, le=300, description="Candle interval in seconds"),
    limit: int = Query(120, ge=20, le=260, description="Maximum bars to return"),
    user_id: str = Query("trader_default", description="Trader ID"),
):
    """
    Returns live rolling OHLCV candlesticks + EMA 20, EMA 50, VWAP overlays and open paper
    position Entry/SL/Target lines for TradingView Lightweight Charts.
    """
    return await paper_engine.get_live_candles_payload(
        symbol=symbol,
        timeframe_seconds=timeframe_seconds,
        limit=limit,
        user_id=user_id,
    )


@router.get("/regime", response_model=MarketRegimeResponse)
async def get_market_volatility_regime(
    symbol: str = Query("NIFTY 50", description="Target NSE index or watchlist symbol"),
):
    """
    Classifies live intraday market regime (TRENDING_BULL, TRENDING_BEAR, RANGEBOUND_LOW_IV,
    or HIGH_VOL_CHOP) from live ATR(14), EMA/VWAP/SuperTrend alignment, and Option Chain IV/PCR.
    """
    return await compute_market_regime(symbol=symbol)


@router.websocket("/ws")
async def websocket_market_stream(websocket: WebSocket):
    """
    High-frequency WebSocket endpoint streaming live ticks and option chain events to frontend.
    """
    await websocket.accept()
    queue = await market_feed.subscribe()
    logger.info("New client connected to market stream WebSocket.")

    try:
        while True:
            # Receive broadcasted tick/option data or check for incoming ping
            msg_json = await queue.get()
            await websocket.send_text(msg_json)
    except WebSocketDisconnect:
        logger.info("Client disconnected from market stream WebSocket.")
    except Exception as e:
        logger.error(f"WebSocket streaming error: {e}")
    finally:
        market_feed.unsubscribe(queue)
