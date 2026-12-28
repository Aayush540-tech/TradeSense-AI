import asyncio
import logging
import platform
import shutil
from typing import Dict
import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class NotificationService:
    """
    Personal workstation notification dispatcher.
    Supports native macOS Notification Center alerts (via osascript) and
    optional private Telegram Bot pings for Risk Guardian tilt breaches and
    Paper Trading strategy fills.
    """

    def __init__(self):
        self.macos_enabled: bool = bool(settings.ENABLE_MACOS_NOTIFICATIONS)
        self.telegram_enabled: bool = bool(settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID)

    def get_status(self) -> Dict[str, bool]:
        return {
            "macos_enabled": self.macos_enabled,
            "macos_supported": platform.system() == "Darwin" and shutil.which("osascript") is not None,
            "telegram_enabled": self.telegram_enabled,
            "telegram_configured": bool(settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID),
        }

    def update_preferences(self, macos_enabled: bool = None, telegram_enabled: bool = None) -> Dict[str, bool]:
        if macos_enabled is not None:
            self.macos_enabled = bool(macos_enabled)
        if telegram_enabled is not None:
            self.telegram_enabled = bool(telegram_enabled) and bool(
                settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID
            )
        return self.get_status()

    async def notify(self, title: str, message: str, subtitle: str = "TradeSense AI") -> Dict[str, bool]:
        """Sends non-blocking alerts across enabled channels."""
        results = {"macos": False, "telegram": False}

        if self.macos_enabled and platform.system() == "Darwin" and shutil.which("osascript"):
            results["macos"] = await self._send_macos(title, message, subtitle)

        if self.telegram_enabled and settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID:
            results["telegram"] = await self._send_telegram(title, message)

        return results

    @staticmethod
    def _escape_applescript(text: str) -> str:
        return (text or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")[:220]

    async def _send_macos(self, title: str, message: str, subtitle: str) -> bool:
        try:
            t = self._escape_applescript(title)
            m = self._escape_applescript(message)
            s = self._escape_applescript(subtitle)
            script = f'display notification "{m}" with title "{t}" subtitle "{s}"'
            proc = await asyncio.create_subprocess_exec(
                "osascript", "-e", script,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=3.0)
            return proc.returncode == 0
        except Exception as e:
            logger.debug(f"macOS notification skipped: {e}")
            return False

    async def _send_telegram(self, title: str, message: str) -> bool:
        try:
            url = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage"
            payload = {
                "chat_id": settings.TELEGRAM_CHAT_ID,
                "text": f"*{title}*\n{message}",
                "parse_mode": "Markdown",
            }
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(url, json=payload)
                return resp.status_code == 200
        except Exception as e:
            logger.warning(f"Telegram notification failed: {e}")
            return False


notification_service = NotificationService()
