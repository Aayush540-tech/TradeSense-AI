import pytest
import asyncio
import json
from unittest.mock import patch, AsyncMock
import redis.asyncio as aioredis
from httpx import AsyncClient, ASGITransport
from starlette.testclient import TestClient
from app.main import app
from app.core.config import settings
from app.core.redis_client import redis_client, RedisManager
from app.services.market_feed import market_feed


@pytest.mark.anyio
async def test_redis_url_scheme_and_ssl_connect_fix():
    """Verifies RedisManager uses redis:// vs rediss:// without passing invalid ssl= kwarg."""
    manager = RedisManager()

    # 1. Plain redis:// when REDIS_SSL is False
    with patch.object(settings, "REDIS_SSL", False), \
         patch.object(settings, "REDIS_HOST", "localhost"), \
         patch.object(settings, "REDIS_PORT", 6379):
        url = manager._build_redis_url()
        assert url == "redis://localhost:6379"
        client = aioredis.from_url(url, decode_responses=True)
        assert client.connection_pool.connection_class.__name__ == "Connection"
        await client.aclose()

    # 2. TLS rediss:// when REDIS_SSL is True (must not raise TypeError for unexpected 'ssl' kwarg)
    with patch.object(settings, "REDIS_SSL", True), \
         patch.object(settings, "REDIS_HOST", "redis.example.local"), \
         patch.object(settings, "REDIS_PORT", 6380):
        url = manager._build_redis_url()
        assert url == "rediss://redis.example.local:6380"
        client = aioredis.from_url(url, decode_responses=True)
        assert client.connection_pool.connection_class.__name__ == "SSLConnection"
        await client.aclose()

    # 3. Verify connect() never passes invalid 'ssl' kwarg to aioredis.from_url
    fake_client = AsyncMock()
    fake_client.ping = AsyncMock(return_value=True)
    fake_client.aclose = AsyncMock()
    with patch.object(settings, "REDIS_SSL", True), \
         patch("app.core.redis_client.aioredis.from_url", return_value=fake_client) as mock_from_url:
        await manager.connect()
        assert manager.is_connected is True
        args, kwargs = mock_from_url.call_args
        assert args[0].startswith("rediss://")
        assert "ssl" not in kwargs
        await manager.disconnect()
        assert manager.is_connected is False


@pytest.mark.anyio
async def test_health_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert "disclaimer" in data


@pytest.mark.anyio
async def test_redis_cache_latency():
    # Verify sub-50ms cache response
    test_key = "test:sub_50ms"
    test_payload = {"index": "NIFTY 50", "ltp": 24150.0}

    await redis_client.set_json(test_key, test_payload, ttl_seconds=10)
    cached = await redis_client.get_json(test_key)
    assert cached == test_payload

    latency = await redis_client.get_latency_ms()
    assert latency < 50.0  # Compliance with Gemini.md sub-50ms requirement


@pytest.mark.anyio
async def test_market_feed_option_chain():
    chain = await market_feed.get_latest_option_chain("NIFTY 50")
    assert chain.underlying == "NIFTY 50"
    assert chain.spot_price > 0
    assert chain.pcr > 0
    assert chain.atm_strike > 0
    assert chain.sentiment in ["BULLISH", "BEARISH", "NEUTRAL"]


@pytest.mark.anyio
async def test_stream_status_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.get("/api/v1/stream/status")
        assert response.status_code == 200
        data = response.json()
        assert "broker_provider" in data
        assert "cache_latency_ms" in data


def test_websocket_stream_receives_tick():
    with TestClient(app) as client:
        with client.websocket_connect("/api/v1/stream/ws") as websocket:
            raw_data = websocket.receive_text()
            data = json.loads(raw_data)
            assert "type" in data
            assert data["type"] in ["TICK", "OPTION_CHAIN"]
            assert "latency_ms" in data

