import logging
from fastapi import APIRouter, Query

from app.schemas.analytics import (
    AnalyticsOverviewResponse,
    CoachDebriefRequest,
    CoachDebriefResponse,
)
from app.services.coach_service import coach_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/analytics", tags=["AI Trading Coach & Performance Analytics"])


@router.get("/overview", response_model=AnalyticsOverviewResponse)
async def get_performance_analytics(
    user_id: str = Query("trader_default", description="Trader ID"),
    days: int = Query(30, ge=1, le=365, description="Lookback window in days"),
):
    """
    Aggregates journal trades, paper trades, risk alerts, and deployed strategies from SQLite
    into hour-of-day IST performance buckets, Emotional Tilt Cost (₹), and Backtest-vs-Live drift.
    """
    return coach_service.compute_overview(user_id=user_id, days=days)


@router.post("/debrief", response_model=CoachDebriefResponse)
async def generate_eod_ai_coach_debrief(
    request: CoachDebriefRequest = CoachDebriefRequest(),
    user_id: str = Query("trader_default", description="Trader ID"),
):
    """
    Generates an End-of-Day AI Trading Coach report (English, Hindi, Gujarati, or Marathi)
    diagnosing tilt cost, best/worst IST sessions, mistake patterns, and tomorrow's risk action plan.
    """
    return coach_service.generate_debrief(request, user_id=user_id)
