import os
import tempfile
import pytest

from app.core.database import local_db
from app.services.alerts_service import alert_engine
from app.services.notification_service import notification_service
from app.services.paper_trading_service import paper_engine
from app.services.risk_engine import risk_engine
from app.services.upstox_service import upstox_client


@pytest.fixture(scope="session", autouse=True)
def isolated_test_sqlite_db():
    """
    Ensures automated test runs always use an isolated temporary SQLite database
    and silent notifications so personal data and desktop banners are untouched.
    """
    with tempfile.TemporaryDirectory(prefix="tradesense_test_") as tmp_dir:
        test_db_path = os.path.join(tmp_dir, "test_tradesense.db")
        local_db.reconfigure(test_db_path)
        notification_service.update_preferences(macos_enabled=False, telegram_enabled=False)
        risk_engine.clear_memory_cache()
        paper_engine.clear_memory_cache()
        alert_engine.clear_memory_cache()
        upstox_client.clear_cached_state()
        yield test_db_path
        risk_engine.clear_memory_cache()
        paper_engine.clear_memory_cache()
        alert_engine.clear_memory_cache()
        upstox_client.clear_cached_state()
