import json
import logging
import re
from typing import Any, Dict, List, Literal, Optional, Union
import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from app.core.config import settings
from app.services.gemini_service import gemini_service

logger = logging.getLogger(__name__)

ALLOWED_INDICATORS = {
    "close",
    "open",
    "high",
    "low",
    "ema_9",
    "ema_20",
    "ema_50",
    "ema_200",
    "sma_20",
    "vwap",
    "rsi_14",
    "atr_14",
    "supertrend",
    "supertrend_dir",
    "macd",
    "macd_signal",
    "macd_hist",
    "bb_upper",
    "bb_mid",
    "bb_lower",
}


class RuleCondition(BaseModel):
    left: str = Field(..., description="Indicator key (e.g. close, ema_20, rsi_14, macd, supertrend_dir)")
    operator: Literal["crosses_above", "crosses_below", "greater_than", "less_than"]
    right: Union[str, float] = Field(..., description="Target indicator key or numeric threshold")


class CompiledStrategyRule(BaseModel):
    name: str
    direction: Literal["BUY", "SELL"] = "BUY"
    conditions: List[RuleCondition]
    description: str
    entry_start_time: Optional[str] = Field(default=None, description="Optional HH:MM session entry start filter")
    entry_end_time: Optional[str] = Field(default=None, description="Optional HH:MM session entry end filter")
    stop_loss_pct: Optional[float] = Field(default=None, gt=0, le=20.0)
    target_pct: Optional[float] = Field(default=None, gt=0, le=50.0)
    trailing_sl_pct: Optional[float] = Field(default=None, gt=0, le=20.0)
    compiler_source: Literal["gemini", "deterministic"] = "deterministic"
    # Backwards-compatible summary keys for existing tests & UI
    type: str = "CUSTOM_RULE"
    fast_ind: str = "close"
    slow_ind: Union[str, float] = "ema_200"
    condition: str = "crosses_above"


def compute_dataframe_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """
    Enriches an OHLCV DataFrame with the full Phase P5 indicator suite:
    EMA 9/20/50/200, SMA 20, RSI 14, Session VWAP, ATR 14, SuperTrend (10, 3),
    MACD (12, 26, 9), and Bollinger Bands (20, 2).
    """
    df = df.copy()
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    vol = pd.to_numeric(df["volume"], errors="coerce").fillna(1.0) if "volume" in df.columns else pd.Series(1.0, index=df.index)
    vol = vol.replace(0, 1.0)

    # Moving averages
    df["ema_9"] = close.ewm(span=9, adjust=False).mean().round(2)
    df["ema_20"] = close.ewm(span=20, adjust=False).mean().round(2)
    df["ema_50"] = close.ewm(span=50, adjust=False).mean().round(2)
    df["ema_200"] = close.ewm(span=200, adjust=False).mean().round(2)
    df["sma_20"] = close.rolling(window=20, min_periods=1).mean().round(2)

    # RSI 14 (properly handles zero-loss monotonic rallies as RSI=100 and flat series as RSI=50)
    delta = close.diff()
    gain = delta.where(delta > 0, 0.0).rolling(window=14, min_periods=1).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(window=14, min_periods=1).mean()
    rs = gain / loss.replace(0.0, np.nan)
    rsi_raw = 100.0 - (100.0 / (1.0 + rs))
    rsi = np.where(loss == 0.0, np.where(gain > 0.0, 100.0, 50.0), rsi_raw)
    df["rsi_14"] = pd.Series(rsi, index=df.index).fillna(50.0).round(2)

    # Session-reset VWAP (resets daily when timestamp has YYYY-MM-DD date prefix)
    typical_price = (high + low + close) / 3.0
    if "timestamp" in df.columns:
        day_key = df["timestamp"].astype(str).str.slice(0, 10)
    else:
        day_key = pd.Series("session", index=df.index)
    pv = typical_price * vol
    cum_pv = pv.groupby(day_key).cumsum()
    cum_vol = vol.groupby(day_key).cumsum().replace(0, 1.0)
    df["vwap"] = (cum_pv / cum_vol).round(2)

    # ATR 14
    prev_close = close.shift(1).fillna(close)
    tr = pd.concat(
        [(high - low).abs(), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    atr = tr.rolling(window=14, min_periods=1).mean()
    df["atr_14"] = atr.round(2)

    # SuperTrend (period=10, multiplier=3.0)
    st_atr = tr.rolling(window=10, min_periods=1).mean()
    hl2 = (high + low) / 2.0
    basic_upper = (hl2 + 3.0 * st_atr).to_numpy()
    basic_lower = (hl2 - 3.0 * st_atr).to_numpy()
    c_arr = close.to_numpy()

    n = len(df)
    final_upper = np.copy(basic_upper)
    final_lower = np.copy(basic_lower)
    st_vals = np.zeros(n)
    st_dir = np.ones(n, dtype=int)

    for i in range(n):
        if i == 0:
            st_dir[i] = 1
            st_vals[i] = final_lower[i]
            continue
        final_upper[i] = (
            basic_upper[i]
            if (basic_upper[i] < final_upper[i - 1] or c_arr[i - 1] > final_upper[i - 1])
            else final_upper[i - 1]
        )
        final_lower[i] = (
            basic_lower[i]
            if (basic_lower[i] > final_lower[i - 1] or c_arr[i - 1] < final_lower[i - 1])
            else final_lower[i - 1]
        )
        if st_dir[i - 1] == 1:
            if c_arr[i] < final_lower[i]:
                st_dir[i] = -1
                st_vals[i] = final_upper[i]
            else:
                st_dir[i] = 1
                st_vals[i] = final_lower[i]
        else:
            if c_arr[i] > final_upper[i]:
                st_dir[i] = 1
                st_vals[i] = final_lower[i]
            else:
                st_dir[i] = -1
                st_vals[i] = final_upper[i]

    df["supertrend"] = np.round(st_vals, 2)
    df["supertrend_dir"] = st_dir

    # MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    macd_sig = macd.ewm(span=9, adjust=False).mean()
    df["macd"] = macd.round(2)
    df["macd_signal"] = macd_sig.round(2)
    df["macd_hist"] = (macd - macd_sig).round(2)

    # Bollinger Bands (20, 2)
    std20 = close.rolling(window=20, min_periods=1).std().fillna(0.0)
    df["bb_mid"] = df["sma_20"]
    df["bb_upper"] = (df["sma_20"] + 2.0 * std20).round(2)
    df["bb_lower"] = (df["sma_20"] - 2.0 * std20).round(2)

    return df


def compute_latest_bar_indicators(bars: List[dict]) -> Dict[str, float]:
    """Computes the full Phase P5 indicator snapshot from a list of live OHLC bars."""
    if not bars:
        return {}
    df = pd.DataFrame(bars)
    if "volume" not in df.columns:
        df["volume"] = 1.0
    enriched = compute_dataframe_indicators(df)
    last = enriched.iloc[-1]
    result: Dict[str, float] = {}
    for col in ALLOWED_INDICATORS:
        if col in enriched.columns:
            val = last[col]
            if pd.notna(val):
                result[col] = round(float(val), 2)
    return result


def _extract_time_window(prompt_lower: str):
    start_t: Optional[str] = None
    end_t: Optional[str] = None

    if "avoid first 15" in prompt_lower or "skip first 15" in prompt_lower:
        start_t = "09:30"
    elif "avoid first 30" in prompt_lower or "skip first 30" in prompt_lower:
        start_t = "09:45"

    between_m = re.search(
        r"between\s+(\d{1,2}:\d{2})\s+(?:and|to|-)\s+(\d{1,2}:\d{2})",
        prompt_lower,
    )
    if between_m:
        start_t = _pad_hhmm(between_m.group(1))
        end_t = _pad_hhmm(between_m.group(2))
    else:
        after_m = re.search(r"after\s+(\d{1,2}:\d{2})", prompt_lower)
        if after_m:
            start_t = _pad_hhmm(after_m.group(1))
        before_m = re.search(r"before\s+(\d{1,2}:\d{2})", prompt_lower)
        if before_m:
            end_t = _pad_hhmm(before_m.group(1))

    return start_t, end_t


def _pad_hhmm(val: str) -> str:
    h, m = val.split(":")
    return f"{int(h):02d}:{int(m):02d}"


def _extract_risk_params(prompt_lower: str):
    sl_pct: Optional[float] = None
    tgt_pct: Optional[float] = None
    tsl_pct: Optional[float] = None

    tsl_m = re.search(r"(?:trailing\s*(?:sl|stop\s*loss)?)\s*(?:of\s*)?(\d+(?:\.\d+)?)\s*%", prompt_lower)
    if tsl_m:
        tsl_pct = float(tsl_m.group(1))

    sl_m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:sl|stop\s*loss)|(?:sl|stop\s*loss)\s*(?:of\s*|at\s*)?(\d+(?:\.\d+)?)\s*%", prompt_lower)
    if sl_m:
        sl_pct = float(sl_m.group(1) or sl_m.group(2))

    tgt_m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:target|tgt|profit)|(?:target|tgt)\s*(?:of\s*|at\s*)?(\d+(?:\.\d+)?)\s*%", prompt_lower)
    if tgt_m:
        tgt_pct = float(tgt_m.group(1) or tgt_m.group(2))

    return sl_pct, tgt_pct, tsl_pct


def compile_deterministic_strategy(prompt: str) -> CompiledStrategyRule:
    """
    Rich deterministic parser supporting Long/Short directions, compound AND rules across
    EMA 9/20/50/200, VWAP, SuperTrend, MACD, Bollinger Bands, and RSI 14, plus
    session time filters and SL/Target extraction.
    """
    p = prompt.lower().strip()

    # 1. Detect Long (BUY) vs Short (SELL)
    short_markers = ("short ", "sell ", "bearish", "death cross", "crosses below", "breakdown", "below vwap", "below supertrend")
    long_markers = ("buy ", "long ", "bullish", "golden cross", "oversold", "crosses above", "bounce", "above vwap")
    is_short = any(m in p for m in short_markers) and not (
        p.startswith("buy") or p.startswith("long") or "test buying" in p or "golden cross" in p
    )
    direction: Literal["BUY", "SELL"] = "SELL" if is_short else "BUY"

    conditions: List[RuleCondition] = []
    name_parts: List[str] = []

    # 2. Extract primary & compound indicator conditions
    if "vwap" in p:
        if direction == "SELL" or "below vwap" in p:
            op = "crosses_below" if ("cross" in p or "break" in p) else "less_than"
            conditions.append(RuleCondition(left="close", operator=op, right="vwap"))
            name_parts.append("VWAP Short")
        else:
            op = "crosses_above" if ("cross" in p or "break" in p) else "greater_than"
            conditions.append(RuleCondition(left="close", operator=op, right="vwap"))
            name_parts.append("VWAP Long")

    if "supertrend" in p or "super trend" in p:
        if direction == "SELL":
            conditions.append(RuleCondition(left="supertrend_dir", operator="less_than", right=0.0))
            name_parts.append("SuperTrend Bearish")
        else:
            conditions.append(RuleCondition(left="supertrend_dir", operator="greater_than", right=0.0))
            name_parts.append("SuperTrend Bullish")

    if "macd" in p:
        if direction == "SELL":
            op = "crosses_below" if "cross" in p else "less_than"
            conditions.append(RuleCondition(left="macd", operator=op, right="macd_signal"))
            name_parts.append("MACD Bearish")
        else:
            op = "crosses_above" if "cross" in p else "greater_than"
            conditions.append(RuleCondition(left="macd", operator=op, right="macd_signal"))
            name_parts.append("MACD Bullish")

    if "bollinger" in p or re.search(r"\bbb\b", p):
        if direction == "SELL" or "upper" in p:
            op = "crosses_below" if ("reversal" in p or "reject" in p or direction == "SELL") else "crosses_above"
            conditions.append(RuleCondition(left="close", operator=op, right="bb_upper"))
            name_parts.append("Bollinger Upper")
        else:
            conditions.append(RuleCondition(left="close", operator="crosses_above", right="bb_lower"))
            name_parts.append("Bollinger Lower Bounce")

    if "200" in p and ("ema" in p or "moving average" in p):
        op = "crosses_below" if direction == "SELL" else "crosses_above"
        conditions.append(RuleCondition(left="close", operator=op, right="ema_200"))
        name_parts.append("200 EMA Trend Reversal" if direction == "BUY" else "200 EMA Breakdown")
    elif "golden cross" in p or "death cross" in p or ("20" in p and "50" in p and "ema" in p) or ("20" in p and "50" in p):
        op = "crosses_below" if (direction == "SELL" or "death cross" in p) else "crosses_above"
        if "death cross" in p:
            direction = "SELL"
        conditions.append(RuleCondition(left="ema_20", operator=op, right="ema_50"))
        name_parts.append("EMA 20/50 Momentum Crossover" if direction == "BUY" else "EMA 20/50 Death Cross")
    elif "9" in p and "20" in p and "ema" in p:
        op = "crosses_below" if direction == "SELL" else "crosses_above"
        conditions.append(RuleCondition(left="ema_9", operator=op, right="ema_20"))
        name_parts.append("EMA 9/20 Scalp Cross")

    # RSI condition (works standalone OR as a compound AND filter with VWAP/EMA/MACD!)
    if "rsi" in p or "oversold" in p or "overbought" in p:
        rsi_lt = re.search(r"rsi(?:\s*14)?\s*(?:<|below|under|less than)\s*(\d+(?:\.\d+)?)", p)
        rsi_gt = re.search(r"rsi(?:\s*14)?\s*(?:>|above|over|greater than)\s*(\d+(?:\.\d+)?)", p)
        if rsi_lt:
            thresh = float(rsi_lt.group(1))
            op = "crosses_below" if (not conditions and "cross" in p) else "less_than"
            conditions.append(RuleCondition(left="rsi_14", operator=op, right=thresh))
            name_parts.append(f"RSI < {int(thresh)}")
        elif rsi_gt:
            thresh = float(rsi_gt.group(1))
            op = "crosses_above" if (not conditions and ("cross" in p or thresh <= 35)) else "greater_than"
            conditions.append(RuleCondition(left="rsi_14", operator=op, right=thresh))
            name_parts.append(f"RSI > {int(thresh)}")
        elif "overbought" in p or ("70" in p and direction == "SELL"):
            conditions.append(RuleCondition(left="rsi_14", operator="crosses_below", right=70.0))
            name_parts.append("RSI 70 Overbought Short")
        elif "30" in p or "oversold" in p:
            conditions.append(RuleCondition(left="rsi_14", operator="crosses_above", right=30.0))
            name_parts.append("RSI Mean Reversion (Oversold Bounce)")

    # Generic breakout / default fallback
    if not conditions:
        if "breakout" in p or "high" in p:
            conditions.append(RuleCondition(left="close", operator="greater_than", right="ema_20"))
            name_parts.append("Intraday Range Breakout")
        elif direction == "SELL":
            conditions.append(RuleCondition(left="close", operator="crosses_below", right="ema_20"))
            name_parts.append("EMA 20 Short Breakdown")
        else:
            conditions.append(RuleCondition(left="close", operator="crosses_above", right="ema_200"))
            name_parts.append("200 EMA Trend Reversal")

    start_t, end_t = _extract_time_window(p)
    sl_pct, tgt_pct, tsl_pct = _extract_risk_params(p)

    # Preserve exact historical names for single-indicator classic rules
    if len(name_parts) == 1:
        strat_name = name_parts[0]
    else:
        strat_name = " + ".join(name_parts)

    cond_text = " AND ".join(f"{c.left} {c.operator.replace('_', ' ')} {c.right}" for c in conditions)
    time_suffix = f" [Session {start_t or '09:15'}–{end_t or '15:15'}]" if (start_t or end_t) else ""
    description = f"{'Short' if direction == 'SELL' else 'Long'} entry when {cond_text}.{time_suffix}"

    primary = conditions[0]
    return CompiledStrategyRule(
        name=strat_name,
        direction=direction,
        conditions=conditions,
        description=description,
        entry_start_time=start_t,
        entry_end_time=end_t,
        stop_loss_pct=sl_pct,
        target_pct=tgt_pct,
        trailing_sl_pct=tsl_pct,
        compiler_source="deterministic",
        type=f"{direction}_{primary.left.upper()}",
        fast_ind=primary.left,
        slow_ind=primary.right,
        condition=primary.operator,
    )


def compile_strategy(prompt: str, allow_llm: bool = True) -> CompiledStrategyRule:
    """
    Compiles a natural-language trading prompt into a validated CompiledStrategyRule.
    Uses Gemini structured JSON compilation when live API credentials are configured,
    with automatic validation and deterministic fallback.
    """
    det_rule = compile_deterministic_strategy(prompt)
    if not allow_llm or not (gemini_service.is_live and gemini_service.client):
        return det_rule

    try:
        from google.genai import types

        allowed_list = ", ".join(sorted(ALLOWED_INDICATORS))
        sys_prompt = (
            "You are a quantitative strategy compiler. Convert the user's trading rule into strict JSON ONLY.\n"
            f"Allowed indicator keys: [{allowed_list}].\n"
            "Allowed operators: crosses_above, crosses_below, greater_than, less_than.\n"
            "Allowed directions: BUY, SELL.\n"
            "Return JSON matching: "
            '{"name":"...","direction":"BUY|SELL","conditions":[{"left":"...","operator":"...","right":"indicator_or_number"}],'
            '"description":"...","entry_start_time":"HH:MM or null","entry_end_time":"HH:MM or null",'
            '"stop_loss_pct":number_or_null,"target_pct":number_or_null,"trailing_sl_pct":number_or_null}'
        )
        resp = gemini_service.client.models.generate_content(
            model=settings.GEMINI_CHAT_MODEL,
            contents=f"Compile this strategy prompt to strict JSON:\n{prompt}",
            config=types.GenerateContentConfig(
                temperature=0.1,
                system_instruction=sys_prompt,
                response_mime_type="application/json",
            ),
        )
        raw = (resp.text or "").strip()
        raw = re.sub(r"^```json\s*|\s*```$", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()
        parsed = json.loads(raw)

        # Validate every condition uses only whitelisted indicators
        valid_conds: List[RuleCondition] = []
        for c in parsed.get("conditions", []):
            left = str(c.get("left", "")).lower().strip()
            right = c.get("right")
            if left not in ALLOWED_INDICATORS:
                continue
            if isinstance(right, str):
                right = right.lower().strip()
                if right not in ALLOWED_INDICATORS:
                    try:
                        right = float(right)
                    except ValueError:
                        continue
            valid_conds.append(RuleCondition(left=left, operator=c["operator"], right=right))

        if not valid_conds:
            return det_rule

        primary = valid_conds[0]
        return CompiledStrategyRule(
            name=str(parsed.get("name") or det_rule.name)[:80],
            direction="SELL" if str(parsed.get("direction", "BUY")).upper() == "SELL" else "BUY",
            conditions=valid_conds,
            description=str(parsed.get("description") or det_rule.description)[:240],
            entry_start_time=parsed.get("entry_start_time") or det_rule.entry_start_time,
            entry_end_time=parsed.get("entry_end_time") or det_rule.entry_end_time,
            stop_loss_pct=parsed.get("stop_loss_pct") or det_rule.stop_loss_pct,
            target_pct=parsed.get("target_pct") or det_rule.target_pct,
            trailing_sl_pct=parsed.get("trailing_sl_pct") or det_rule.trailing_sl_pct,
            compiler_source="gemini",
            type=f"{parsed.get('direction', 'BUY')}_{primary.left.upper()}",
            fast_ind=primary.left,
            slow_ind=primary.right,
            condition=primary.operator,
        )
    except Exception as exc:
        logger.debug(f"Gemini strategy compilation fallback to deterministic parser: {exc}")
        return det_rule


def _extract_hhmm(ts_str: Optional[str]) -> Optional[str]:
    if not ts_str:
        return None
    m = re.search(r"(\d{2}:\d{2})", str(ts_str))
    return m.group(1) if m else None


def evaluate_compiled_conditions(
    rule: CompiledStrategyRule,
    prev_ind: Dict[str, Any],
    curr_ind: Dict[str, Any],
    timestamp_str: Optional[str] = None,
    require_candle_close_for_level_only: bool = False,
    candle_closed: bool = True,
) -> bool:
    """
    Evaluates a CompiledStrategyRule (all AND conditions + optional session time window)
    against previous and current indicator snapshots.
    Shared identically between historical Backtest Studio and live Paper Trading!
    """
    if not rule.conditions:
        return False

    # Session time window check
    if rule.entry_start_time or rule.entry_end_time:
        hhmm = _extract_hhmm(timestamp_str)
        if hhmm:
            if rule.entry_start_time and hhmm < rule.entry_start_time:
                return False
            if rule.entry_end_time and hhmm > rule.entry_end_time:
                return False

    has_crossover = any(c.operator in ("crosses_above", "crosses_below") for c in rule.conditions)
    if require_candle_close_for_level_only and not has_crossover and not candle_closed:
        return False

    for cond in rule.conditions:
        prev_l = prev_ind.get(cond.left)
        curr_l = curr_ind.get(cond.left)
        if prev_l is None or curr_l is None:
            return False
        prev_l = float(prev_l)
        curr_l = float(curr_l)

        if isinstance(cond.right, (int, float)):
            prev_r = float(cond.right)
            curr_r = float(cond.right)
        else:
            prev_r_raw = prev_ind.get(cond.right)
            curr_r_raw = curr_ind.get(cond.right)
            if prev_r_raw is None or curr_r_raw is None:
                return False
            prev_r = float(prev_r_raw)
            curr_r = float(curr_r_raw)

        if cond.operator == "crosses_above":
            if not (prev_l <= prev_r and curr_l > curr_r):
                return False
        elif cond.operator == "crosses_below":
            if not (prev_l >= prev_r and curr_l < curr_r):
                return False
        elif cond.operator == "greater_than":
            if not (curr_l > curr_r):
                return False
        elif cond.operator == "less_than":
            if not (curr_l < curr_r):
                return False

    return True
