import os
from typing import Optional, Literal
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_BACKEND_ENV_PATH = os.path.join(_BACKEND_DIR, ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(_BACKEND_ENV_PATH, ".env"),
        env_file_encoding="utf-8",
        extra="ignore"
    )

    # App
    APP_NAME: str = "TradeSense AI"
    APP_ENV: str = "development"
    DEBUG: bool = True
    PORT: int = 8000
    HOST: str = "0.0.0.0"

    # Local SQLite Persistence (Personal Trade Journal & Paper Trading)
    SQLITE_DB_PATH: str = os.path.join(_BACKEND_DIR, "data", "tradesense.db")

    # Redis / Cloud Memorystore
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_PASSWORD: Optional[str] = None
    REDIS_SSL: bool = False
    REDIS_TIMEOUT_MS: int = 50

    # Google Cloud & Gemini AI
    GCP_PROJECT_ID: Optional[str] = None
    GCP_REGION: str = "asia-south1"
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_CHAT_MODEL: str = "gemini-2.5-flash"
    GEMINI_RESEARCH_MODEL: str = "gemini-2.5-pro"
    GOOGLE_APPLICATION_CREDENTIALS: Optional[str] = None

    # Broker Integration
    BROKER_PROVIDER: Literal["mock", "dhan", "upstox", "zerodha"] = "mock"
    DHAN_CLIENT_ID: Optional[str] = None
    DHAN_ACCESS_TOKEN: Optional[str] = None
    UPSTOX_API_KEY: Optional[str] = None
    UPSTOX_API_SECRET: Optional[str] = None
    UPSTOX_REDIRECT_URI: str = "http://localhost:8000/api/v1/auth/upstox/callback"
    UPSTOX_ACCESS_TOKEN: Optional[str] = None
    ZERODHA_API_KEY: Optional[str] = None
    ZERODHA_API_SECRET: Optional[str] = None
    ZERODHA_ACCESS_TOKEN: Optional[str] = None

    # Personal Workstation Notifications (macOS & optional Telegram Bot)
    ENABLE_MACOS_NOTIFICATIONS: bool = False
    TELEGRAM_BOT_TOKEN: Optional[str] = None
    TELEGRAM_CHAT_ID: Optional[str] = None

    # Optional Single-User PIN Lock (recommended when using ./start.sh --lan for private phone access)
    WORKSTATION_PIN: Optional[str] = None
    AUTO_BACKUP_KEEP_DAYS: int = 14

    # SEBI Compliance Prompt Guardrail
    SEBI_DISCLAIMER_TEXT: str = (
        "Disclaimer: TradeSense AI is an educational and analytical research platform. "
        "We do not provide direct buy/sell recommendations or financial advice. "
        "Trading in equities and F&O involves substantial risk of loss."
    )


settings = Settings()
