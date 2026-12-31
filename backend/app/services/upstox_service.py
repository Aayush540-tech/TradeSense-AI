import asyncio
from datetime import datetime, timezone, timedelta
import logging
from typing import Any, Dict, List, Optional, Set
from urllib.parse import quote, urlencode
import httpx

from app.core.config import settings
from app.core.database import local_db
from app.schemas.market import OptionChainSummary, TickData
from app.schemas.risk import TradeOrder

logger = logging.getLogger(__name__)

UPSTOX_BASE_URL = "https://api.upstox.com/v2"
UPSTOX_V3_BASE_URL = "https://api.upstox.com/v3"

# Standard Upstox v2 instrument keys for major Indian indices
UPSTOX_INDEX_KEYS: Dict[str, str] = {
    "NIFTY 50": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "SENSEX": "BSE_INDEX|SENSEX",
}

UPSTOX_STRIKE_STEPS: Dict[str, int] = {
    "NIFTY 50": 50,
    "BANKNIFTY": 100,
    "FINNIFTY": 50,
    "SENSEX": 100,
}

# Popular liquid NSE Equity catalog with official Upstox v2 NSE_EQ ISIN instrument keys
NSE_EQUITY_CATALOG: Dict[str, Dict[str, Any]] = {
    "RELIANCE": {"instrument_key": "NSE_EQ|INE002A01018", "base_price": 1285.0, "sector": "Energy & Telecom"},
    "HDFCBANK": {"instrument_key": "NSE_EQ|INE040A01034", "base_price": 1765.0, "sector": "Banking"},
    "ICICIBANK": {"instrument_key": "NSE_EQ|INE090A01021", "base_price": 1310.0, "sector": "Banking"},
    "INFY": {"instrument_key": "NSE_EQ|INE009A01021", "base_price": 1920.0, "sector": "IT Services"},
    "TCS": {"instrument_key": "NSE_EQ|INE467B01029", "base_price": 4180.0, "sector": "IT Services"},
    "TATAMOTORS": {"instrument_key": "NSE_EQ|INE155A01022", "base_price": 785.0, "sector": "Auto"},
    "SBIN": {"instrument_key": "NSE_EQ|INE062A01020", "base_price": 840.0, "sector": "PSU Banking"},
    "BHARTIARTL": {"instrument_key": "NSE_EQ|INE397D01024", "base_price": 1645.0, "sector": "Telecom"},
    "ITC": {"instrument_key": "NSE_EQ|INE154A01025", "base_price": 478.0, "sector": "FMCG"},
    "LT": {"instrument_key": "NSE_EQ|INE018A01030", "base_price": 3620.0, "sector": "Infrastructure"},
    "AXISBANK": {"instrument_key": "NSE_EQ|INE238A01034", "base_price": 1150.0, "sector": "Banking"},
    "BAJFINANCE": {"instrument_key": "NSE_EQ|INE296A01024", "base_price": 7120.0, "sector": "NBFC"},
}


class UpstoxClient:
    """
    Lightweight async Upstox API v2 client using httpx (₹0/month market data tier).
    Handles:
    - OAuth2 Login URL generation & authorization code token exchange
    - Local SQLite persistence for daily access tokens
    - Live Full Market Quotes for NIFTY 50, BANKNIFTY, FINNIFTY, SENSEX
    - Live Option Chain + PCR + ATM IV calculation
    - Intraday 1-minute historical candles for live strategy EMA/RSI warmup
    - Read-only executed Order Book retrieval for Risk Guardian auto-sync
    """

    def __init__(self):
        self._access_token: Optional[str] = None
        self._user_name: Optional[str] = None
        self._user_email: Optional[str] = None
        self._token_updated_at: Optional[str] = None
        self._expiry_cache: Dict[str, str] = {}
        self._synced_order_ids: Set[str] = set()
        self._loaded_from_db: bool = False

    def _ensure_token_loaded(self):
        if self._loaded_from_db:
            return
        self._loaded_from_db = True
        saved = local_db.load_broker_token("upstox")
        if saved and saved.get("access_token"):
            self._access_token = saved["access_token"]
            self._user_name = saved.get("user_name")
            self._user_email = saved.get("user_email")
            self._token_updated_at = saved.get("updated_at")
        elif settings.UPSTOX_ACCESS_TOKEN:
            self._access_token = settings.UPSTOX_ACCESS_TOKEN
            self._user_name = "Configured via .env"

    def clear_cached_state(self):
        self._access_token = None
        self._user_name = None
        self._user_email = None
        self._token_updated_at = None
        self._expiry_cache.clear()
        self._synced_order_ids.clear()
        self._loaded_from_db = False

    @property
    def has_credentials(self) -> bool:
        return bool(settings.UPSTOX_API_KEY and settings.UPSTOX_API_SECRET)

    @property
    def is_authenticated(self) -> bool:
        self._ensure_token_loaded()
        return bool(self._access_token)

    def get_access_token(self) -> Optional[str]:
        self._ensure_token_loaded()
        return self._access_token

    def get_connection_info(self) -> Dict[str, Any]:
        self._ensure_token_loaded()
        return {
            "provider": "upstox",
            "api_key_configured": self.has_credentials,
            "is_authenticated": bool(self._access_token),
            "user_name": self._user_name,
            "user_email": self._user_email,
            "token_updated_at": self._token_updated_at,
            "redirect_uri": settings.UPSTOX_REDIRECT_URI,
        }

    def get_login_url(self) -> str:
        if not settings.UPSTOX_API_KEY:
            raise ValueError(
                "UPSTOX_API_KEY is not set in backend/.env. "
                "Create a free Upstox developer app at https://account.upstox.com/developer/apps "
                "and add UPSTOX_API_KEY & UPSTOX_API_SECRET to backend/.env."
            )
        query = urlencode({
            "response_type": "code",
            "client_id": settings.UPSTOX_API_KEY,
            "redirect_uri": settings.UPSTOX_REDIRECT_URI,
        })
        return f"{UPSTOX_BASE_URL}/login/authorization/dialog?{query}"

    def set_access_token(
        self,
        access_token: str,
        user_name: Optional[str] = None,
        user_email: Optional[str] = None,
    ):
        token_clean = access_token.strip()
        if not token_clean:
            raise ValueError("Access token cannot be empty.")
        self._access_token = token_clean
        self._user_name = user_name or "Upstox Trader"
        self._user_email = user_email
        self._token_updated_at = datetime.now(timezone.utc).isoformat()
        self._loaded_from_db = True
        local_db.save_broker_token("upstox", token_clean, self._user_name, self._user_email)

    def disconnect(self):
        self._access_token = None
        self._user_name = None
        self._user_email = None
        self._token_updated_at = None
        self._expiry_cache.clear()
        self._loaded_from_db = True
        local_db.delete_broker_token("upstox")

    def _auth_headers(self) -> Dict[str, str]:
        token = self.get_access_token()
        if not token:
            raise RuntimeError("Upstox is not authenticated. Connect via OAuth or set an access token.")
        return {
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        }

    async def exchange_code_for_token(self, code: str) -> Dict[str, Any]:
        if not self.has_credentials:
            raise ValueError("UPSTOX_API_KEY and UPSTOX_API_SECRET must be configured in backend/.env.")

        url = f"{UPSTOX_BASE_URL}/login/authorization/token"
        form = {
            "code": code,
            "client_id": settings.UPSTOX_API_KEY,
            "client_secret": settings.UPSTOX_API_SECRET,
            "redirect_uri": settings.UPSTOX_REDIRECT_URI,
            "grant_type": "authorization_code",
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                data=form,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            if resp.status_code != 200:
                raise RuntimeError(f"Upstox token exchange failed ({resp.status_code}): {resp.text[:300]}")
            payload = resp.json()

        access_token = payload.get("access_token")
        if not access_token:
            raise RuntimeError("Upstox token response did not include access_token.")

        self.set_access_token(
            access_token=access_token,
            user_name=payload.get("user_name") or payload.get("user_id") or "Upstox Trader",
            user_email=payload.get("email"),
        )
        return self.get_connection_info()

    def get_active_instrument_map(self) -> Dict[str, str]:
        """Combines core indices + persisted custom NSE stock watchlist into a single Upstox key map."""
        combined = dict(UPSTOX_INDEX_KEYS)
        for item in local_db.load_watchlist():
            combined[item["symbol"]] = item["instrument_key"]
        return combined

    def resolve_instrument_key(self, symbol: str) -> Optional[str]:
        active = self.get_active_instrument_map()
        if symbol in active:
            return active[symbol]
        upper = symbol.upper().strip()
        if upper in active:
            return active[upper]
        if upper in NSE_EQUITY_CATALOG:
            return NSE_EQUITY_CATALOG[upper]["instrument_key"]
        return None

    async def fetch_live_quotes(self) -> List[TickData]:
        """Fetches live index + custom watchlist stock quotes from Upstox v2 /market-quote/quotes."""
        inst_map = self.get_active_instrument_map()
        keys_param = ",".join(inst_map.values())
        url = f"{UPSTOX_BASE_URL}/market-quote/quotes"
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, params={"instrument_key": keys_param}, headers=self._auth_headers())
            if resp.status_code != 200:
                raise RuntimeError(f"Upstox quotes error ({resp.status_code}): {resp.text[:200]}")
            data = resp.json().get("data", {})

        return self.parse_quotes_payload(data, instrument_map=inst_map)

    async def fetch_market_data_ws_url(self) -> str:
        """
        Requests an authorized Upstox Market Data Feed v3 WebSocket URL (falls back to v2 endpoint).
        Returns the signed wss:// URL for sub-second streaming ticks.
        """
        urls = [
            f"{UPSTOX_V3_BASE_URL}/feed/market-data-feed/authorize",
            f"{UPSTOX_BASE_URL}/feed/market-data-feed/authorize",
        ]
        last_err = "Unknown authorization error"
        async with httpx.AsyncClient(timeout=5.0) as client:
            for url in urls:
                resp = await client.get(url, headers=self._auth_headers())
                if resp.status_code == 200:
                    data = resp.json().get("data") or {}
                    ws_uri = data.get("authorized_redirect_uri") or data.get("authorizedRedirectUri")
                    if ws_uri:
                        return str(ws_uri)
                last_err = f"HTTP {resp.status_code}: {resp.text[:160]}"
        raise RuntimeError(f"Upstox WS authorize failed: {last_err}")

    @staticmethod
    def build_ws_subscribe_payload(instrument_keys: List[str], mode: str = "ltpc") -> bytes:
        """Builds the Upstox Market Data WebSocket v3 binary-encoded JSON subscription packet."""
        import json as _json
        import uuid as _uuid

        frame = {
            "guid": f"tradesense-{_uuid.uuid4().hex[:10]}",
            "method": "sub",
            "data": {
                "mode": mode,
                "instrumentKeys": list(instrument_keys),
            },
        }
        return _json.dumps(frame).encode("utf-8")

    @staticmethod
    def parse_ws_feed_json(
        payload: Dict[str, Any],
        instrument_map: Optional[Dict[str, str]] = None,
    ) -> List[TickData]:
        """
        Parses Upstox WebSocket Market Data v3 JSON feed frames (ltpc, indexFF, or marketFF)
        into normalized TickData records.
        """
        feeds = payload.get("feeds") if isinstance(payload, dict) else None
        if not isinstance(feeds, dict):
            return []

        active_map = instrument_map or UPSTOX_INDEX_KEYS
        key_to_symbol: Dict[str, str] = {}
        for sym, key in active_map.items():
            key_to_symbol[key] = sym
            key_to_symbol[key.replace("|", ":")] = sym

        now_iso = datetime.now(timezone.utc).isoformat()
        ticks: List[TickData] = []

        for raw_key, entry in feeds.items():
            if not isinstance(entry, dict):
                continue
            symbol = key_to_symbol.get(raw_key) or key_to_symbol.get(raw_key.replace(":", "|"))
            if not symbol:
                continue

            # Support both ltpc mode and fullFeed (indexFF / marketFF) structures
            ff = entry.get("fullFeed") or entry.get("ff") or {}
            sub_ff = ff.get("indexFF") or ff.get("marketFF") or {}
            ltpc = entry.get("ltpc") or sub_ff.get("ltpc") or {}

            ltp = float(ltpc.get("ltp") or 0.0)
            if ltp <= 0:
                continue
            prev_close = float(ltpc.get("cp") or ltp)

            ohlc_list = (sub_ff.get("marketOHLC") or {}).get("ohlc") or []
            day_ohlc = next((o for o in ohlc_list if str(o.get("interval")) in ("1d", "I1", "1D")), None)
            if not day_ohlc and ohlc_list:
                day_ohlc = ohlc_list[0]
            open_p = float((day_ohlc or {}).get("open") or ltp)
            high_p = float((day_ohlc or {}).get("high") or max(ltp, open_p))
            low_p = float((day_ohlc or {}).get("low") or min(ltp, open_p))
            vol = int((day_ohlc or {}).get("vol") or (day_ohlc or {}).get("volume") or sub_ff.get("vtt") or 0)

            net_change = round(ltp - prev_close, 2)
            change_pct = round((net_change / max(prev_close, 0.01)) * 100.0, 2)

            ticks.append(
                TickData(
                    symbol=symbol,
                    ltp=round(ltp, 2),
                    change=net_change,
                    change_percent=change_pct,
                    high=round(high_p, 2),
                    low=round(low_p, 2),
                    open=round(open_p, 2),
                    close=round(prev_close, 2),
                    volume=vol,
                    timestamp=now_iso,
                )
            )
        return ticks

    @staticmethod
    def parse_quotes_payload(
        data: Dict[str, Any],
        instrument_map: Optional[Dict[str, str]] = None,
    ) -> List[TickData]:
        """Parses Upstox v2 /market-quote/quotes JSON response into TickData objects."""
        now_iso = datetime.now(timezone.utc).isoformat()
        ticks: List[TickData] = []
        active_map = instrument_map or UPSTOX_INDEX_KEYS

        # Map both pipe ("NSE_INDEX|Nifty 50") and colon ("NSE_INDEX:Nifty 50") keys cleanly
        normalized_map: Dict[str, Dict[str, Any]] = {}
        for k, v in (data or {}).items():
            if not isinstance(v, dict):
                continue
            normalized_map[k] = v
            normalized_map[k.replace(":", "|")] = v
            if v.get("instrument_token"):
                normalized_map[v["instrument_token"]] = v

        for symbol, inst_key in active_map.items():
            item = normalized_map.get(inst_key) or normalized_map.get(inst_key.replace("|", ":"))
            if not item:
                continue
            ltp = float(item.get("last_price") or 0.0)
            if ltp <= 0:
                continue
            ohlc = item.get("ohlc") or {}
            prev_close = float(ohlc.get("close") or ltp)
            open_p = float(ohlc.get("open") or ltp)
            high_p = float(ohlc.get("high") or ltp)
            low_p = float(ohlc.get("low") or ltp)
            net_change = float(item.get("net_change")) if item.get("net_change") is not None else round(ltp - prev_close, 2)
            change_pct = round((net_change / max(prev_close, 0.01)) * 100.0, 2)
            volume = int(item.get("volume") or 0)

            ticks.append(
                TickData(
                    symbol=symbol,
                    ltp=round(ltp, 2),
                    change=round(net_change, 2),
                    change_percent=change_pct,
                    high=round(high_p, 2),
                    low=round(low_p, 2),
                    open=round(open_p, 2),
                    close=round(prev_close, 2),
                    volume=volume,
                    timestamp=now_iso,
                )
            )
        return ticks

    async def _resolve_nearest_expiry(self, underlying: str) -> str:
        if underlying in self._expiry_cache:
            return self._expiry_cache[underlying]
        inst_key = UPSTOX_INDEX_KEYS.get(underlying, UPSTOX_INDEX_KEYS["NIFTY 50"])
        url = f"{UPSTOX_BASE_URL}/option/contract"
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, params={"instrument_key": inst_key}, headers=self._auth_headers())
                if resp.status_code == 200:
                    contracts = resp.json().get("data") or []
                    expiries = sorted({str(c.get("expiry")) for c in contracts if c.get("expiry")})
                    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                    upcoming = [e for e in expiries if e >= today_str]
                    if upcoming:
                        self._expiry_cache[underlying] = upcoming[0]
                        return upcoming[0]
        except Exception as e:
            logger.debug(f"Upstox expiry lookup fallback for {underlying}: {e}")
        return "current_week"

    async def fetch_full_option_chain_raw(self, underlying: str = "NIFTY 50") -> tuple:
        """Fetches raw strike-by-strike option chain array and resolved expiry label from Upstox v2."""
        inst_key = UPSTOX_INDEX_KEYS.get(underlying, UPSTOX_INDEX_KEYS["NIFTY 50"])
        expiry = await self._resolve_nearest_expiry(underlying)
        url = f"{UPSTOX_BASE_URL}/option/chain"
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(
                url,
                params={"instrument_key": inst_key, "expiry_date": expiry},
                headers=self._auth_headers(),
            )
            if resp.status_code != 200:
                raise RuntimeError(f"Upstox option chain error ({resp.status_code}): {resp.text[:200]}")
            rows = resp.json().get("data") or []
        return rows, expiry

    async def fetch_option_chain(self, underlying: str = "NIFTY 50") -> OptionChainSummary:
        """Fetches live Upstox v2 /option/chain and derives PCR, ATM Strike, ATM IV, and Sentiment."""
        rows, _ = await self.fetch_full_option_chain_raw(underlying)
        return self.parse_option_chain_payload(underlying, rows)

    @staticmethod
    def parse_option_chain_payload(underlying: str, rows: List[Dict[str, Any]]) -> OptionChainSummary:
        """Computes OptionChainSummary (PCR, ATM Strike, ATM IV, Total CE/PE OI) from Upstox chain array."""
        if not rows:
            raise ValueError(f"Empty Upstox option chain data for {underlying}")

        spot = float(rows[0].get("underlying_spot_price") or 0.0)
        step = UPSTOX_STRIKE_STEPS.get(underlying, 50)
        atm_strike = float(round(spot / step) * step) if spot > 0 else float(rows[0].get("strike_price") or 0.0)

        total_ce_oi = 0
        total_pe_oi = 0
        atm_iv_samples: List[float] = []
        nearest_dist = float("inf")

        for item in rows:
            strike = float(item.get("strike_price") or 0.0)
            ce = item.get("call_options") or {}
            pe = item.get("put_options") or {}
            ce_md = ce.get("market_data") or {}
            pe_md = pe.get("market_data") or {}

            total_ce_oi += int(ce_md.get("oi") or 0)
            total_pe_oi += int(pe_md.get("oi") or 0)

            dist = abs(strike - atm_strike)
            if dist <= nearest_dist:
                if dist < nearest_dist:
                    nearest_dist = dist
                    atm_iv_samples = []
                ce_iv = float((ce.get("option_greeks") or {}).get("iv") or 0.0)
                pe_iv = float((pe.get("option_greeks") or {}).get("iv") or 0.0)
                if ce_iv > 0:
                    atm_iv_samples.append(ce_iv)
                if pe_iv > 0:
                    atm_iv_samples.append(pe_iv)

        pcr = round(total_pe_oi / max(total_ce_oi, 1), 2)
        atm_iv = round(sum(atm_iv_samples) / len(atm_iv_samples), 2) if atm_iv_samples else 13.5
        sentiment = "BULLISH" if pcr > 1.15 else ("BEARISH" if pcr < 0.85 else "NEUTRAL")

        return OptionChainSummary(
            underlying=underlying,
            spot_price=round(spot, 2),
            pcr=pcr,
            atm_strike=atm_strike,
            atm_iv=atm_iv,
            total_ce_oi=total_ce_oi,
            total_pe_oi=total_pe_oi,
            sentiment=sentiment,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

    async def fetch_intraday_candles(self, symbol: str = "NIFTY 50", interval: str = "1minute") -> List[dict]:
        """Fetches today's 1-minute intraday candles from Upstox to warm up live strategy EMAs/RSI."""
        inst_key = self.resolve_instrument_key(symbol)
        if not inst_key:
            return []
        encoded_key = quote(inst_key, safe="")
        url = f"{UPSTOX_BASE_URL}/historical-candle/intraday/{encoded_key}/{interval}"
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(url, headers=self._auth_headers())
            if resp.status_code != 200:
                return []
            raw_candles = (resp.json().get("data") or {}).get("candles") or []

        # Upstox returns newest-first [timestamp, open, high, low, close, volume, oi]
        parsed = []
        for c in reversed(raw_candles):
            if len(c) >= 5:
                parsed.append({
                    "timestamp": str(c[0]),
                    "open": float(c[1]),
                    "high": float(c[2]),
                    "low": float(c[3]),
                    "close": float(c[4]),
                    "volume": int(c[5]) if len(c) >= 6 and c[5] is not None else 0,
                })
        return parsed

    async def fetch_historical_candles(
        self,
        symbol: str = "NIFTY 50",
        interval: str = "5minute",
        days: int = 15,
    ) -> List[dict]:
        """
        Fetches multi-day historical OHLCV candles from Upstox API v2 for real-data backtesting.
        Supports indices and NSE equities (catalog or custom watchlist).
        """
        inst_key = self.resolve_instrument_key(symbol)
        if not inst_key:
            raise ValueError(f"Unsupported symbol '{symbol}'. Add it to your NSE Watchlist first.")

        api_interval = "30minute" if interval == "30minute" else "1minute"
        to_date = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d")
        from_date = (datetime.now(timezone(timedelta(hours=5, minutes=30))) - timedelta(days=days)).strftime("%Y-%m-%d")

        encoded_key = quote(inst_key, safe="")
        url = f"{UPSTOX_BASE_URL}/historical-candle/{encoded_key}/{api_interval}/{to_date}/{from_date}"
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.get(url, headers=self._auth_headers())
            if resp.status_code != 200:
                raise RuntimeError(f"Upstox historical candles error ({resp.status_code}): {resp.text[:250]}")
            raw_candles = (resp.json().get("data") or {}).get("candles") or []

        parsed = []
        for c in reversed(raw_candles):
            if len(c) >= 5:
                parsed.append({
                    "timestamp": str(c[0]),
                    "open": float(c[1]),
                    "high": float(c[2]),
                    "low": float(c[3]),
                    "close": float(c[4]),
                    "volume": int(c[5]) if len(c) >= 6 and c[5] is not None else 0,
                })

        if not parsed:
            raise ValueError(f"Upstox returned no historical candles for {symbol} ({from_date} to {to_date}).")

        if interval in ("5minute", "15minute"):
            parsed = self.resample_candles(parsed, minutes=5 if interval == "5minute" else 15)
        return parsed

    @staticmethod
    def resample_candles(candles: List[dict], minutes: int = 5) -> List[dict]:
        """Resamples 1-minute OHLCV candles cleanly into N-minute OHLCV bars."""
        import pandas as pd

        df = pd.DataFrame(candles)
        df["dt"] = pd.to_datetime(df["timestamp"], errors="coerce")
        df = df.dropna(subset=["dt"]).set_index("dt").sort_index()
        agg = df.resample(f"{minutes}min").agg({
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
        }).dropna(subset=["open", "high", "low", "close"])

        return [
            {
                "timestamp": idx.isoformat(),
                "open": round(float(r["open"]), 2),
                "high": round(float(r["high"]), 2),
                "low": round(float(r["low"]), 2),
                "close": round(float(r["close"]), 2),
                "volume": int(r["volume"]),
            }
            for idx, r in agg.iterrows()
        ]

    async def fetch_completed_orders(self) -> List[TradeOrder]:
        """
        Read-only sync of today's completed Upstox orders for Risk Guardian monitoring.
        Deduplicates order IDs already processed in this session.
        """
        url = f"{UPSTOX_BASE_URL}/order/retrieve-all"
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(url, headers=self._auth_headers())
            if resp.status_code != 200:
                raise RuntimeError(f"Upstox order book error ({resp.status_code}): {resp.text[:200]}")
            orders_raw = resp.json().get("data") or []

        return self.parse_completed_orders(orders_raw)

    def parse_completed_orders(self, orders_raw: List[Dict[str, Any]]) -> List[TradeOrder]:
        synced: List[TradeOrder] = []
        for item in orders_raw or []:
            status = str(item.get("status") or "").lower()
            if status not in ("complete", "completed", "filled"):
                continue
            oid = str(item.get("order_id") or "")
            if not oid or oid in self._synced_order_ids:
                continue
            qty = int(item.get("filled_quantity") or item.get("quantity") or 0)
            avg_px = float(item.get("average_price") or item.get("price") or 0.0)
            if qty <= 0 or avg_px <= 0:
                continue
            tx = str(item.get("transaction_type") or "BUY").upper()
            side = "SELL" if tx == "SELL" else "BUY"
            sym = str(item.get("trading_symbol") or item.get("tradingsymbol") or "UPSTOX_ORDER")
            ts = str(item.get("order_timestamp") or datetime.now(timezone.utc).isoformat())

            self._synced_order_ids.add(oid)
            synced.append(
                TradeOrder(
                    order_id=f"upx_{oid}",
                    symbol=sym,
                    transaction_type=side,
                    quantity=qty,
                    price=round(avg_px, 2),
                    pnl=0.0,
                    capital_allocated=round(qty * avg_px, 2),
                    timestamp=ts,
                )
            )
        return synced


upstox_client = UpstoxClient()
