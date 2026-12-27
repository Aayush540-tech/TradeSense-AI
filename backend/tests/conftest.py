import os
import tempfile
import pytest

from app.core.database import local_db
from app.services.paper_trading_service import paper_engine
from app.services.risk_engine import risk_engine


@pytest.fixture(scope="session", autouse=True)
def isolated_test_sqlite_db():
    """
    Ensures automated test runs always use an isolated temporary SQLite database
    so personal trade journal data in backend/data/tradesense.db is never modified.
    """
    with tempfile.TemporaryDirectory(prefix="tradesense_test_") as tmp_dir:
        test_db_path = os.path.join(tmp_dir, "test_tradesense.db")
        local_db.reconfigure(test_db_path)
        risk_engine.clear_memory_cache()
        paper_engine.clear_memory_cache()
        yield test_db_path
        risk_engine.clear_memory_cache()
        paper_engine.clear_memory_cache()
