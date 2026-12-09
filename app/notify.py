"""Telegram messages to the people who run the bot: failed scheduled loads and every logged error."""

import asyncio
import logging
import threading
from datetime import datetime

import httpx

from app.config import BANGKOK, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

logger = logging.getLogger(__name__)


def _send(text: str) -> None:
    """Never raises: a Telegram outage must not stop the work it reports on."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return

    try:
        httpx.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={"chat_id": TELEGRAM_CHAT_ID, "text": text[:4000]},  # Telegram's limit is 4096
            timeout=10.0,
        ).raise_for_status()
    except Exception as error:  # any failure, even a malformed token in .env
        # The URL holds the token, so log only the error type and status; warning, so it is not sent on.
        status = getattr(getattr(error, "response", None), "status_code", "")
        logger.warning("Telegram notify failed: %s %s", type(error).__name__, status)


async def notify(text: str) -> None:
    await asyncio.to_thread(_send, text)


# The logged error (its format string) → what it means to the people reading the chat.
_MEANINGS = {
    "Slip not delivered to %s; copy is in %s": (
        "🖼️ ส่งรูปใบเสร็จเข้าโฟลเดอร์ slips ไม่สำเร็จ",
        "พนักงานส่งบิลสำเร็จแล้ว แต่อีกระบบจะไม่เห็นรูปนี้ รูปสำรองอยู่ใน slips_history ให้คัดลอกเข้า slips เอง",
    ),
    "No receivables loaded": (
        "📂 เปิดบอทแล้วโหลดข้อมูลไม่ได้",
        "พนักงานจะไม่เห็นลูกค้าและบิลจนกว่าจะโหลดสำเร็จ (รอบตั้งเวลาถัดไป หรือสั่งโหลดเองผ่าน /internal/reload)",
    ),
    "Central employee database lookup failed": (
        "👤 เชื่อมต่อฐานข้อมูลพนักงานกลางไม่ได้",
        "พนักงานที่ลงทะเบียนตอนนี้จะลงทะเบียนไม่สำเร็จ",
    ),
    "Failed to handle %s event": (
        "💬 บอทตอบข้อความใน LINE ไม่สำเร็จ",
        "พนักงานกดหรือส่งข้อความแล้วบอทไม่ตอบ อาจต้องกดใหม่",
    ),
    "Exception in ASGI application": (
        "📱 ระบบทำงานผิดพลาด ตอบกลับไม่ได้",
        "หน้าเลือกบิล (LIFF) หรือข้อความจาก LINE ครั้งนั้นใช้งานไม่ได้",
    ),
    "Rich menu setup failed": (
        "📋 ตั้งค่าเมนูด้านล่างใน LINE ไม่สำเร็จ",
        "พนักงานอาจเห็นเมนูเดิมหรือไม่เห็นเมนู",
    ),
    'Job "%s" raised an exception': (
        "⏰ งานที่ตั้งเวลาไว้ทำงานผิดพลาด",
        "งานอัตโนมัติรอบนั้นไม่ได้ทำ (เช่น ล้างการส่งบิลที่ค้างเกิน 24 ชั่วโมง) รอบถัดไปจะลองใหม่เอง",
    ),
}


class TelegramHandler(logging.Handler):
    """Sends ERROR logs. An error already reported by notify() is marked `notified` and skipped."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)

    def emit(self, record: logging.LogRecord) -> None:
        error = record.exc_info[1] if record.exc_info else None

        if getattr(error, "notified", False):
            return

        title, effect = _MEANINGS.get(str(record.msg).strip(), ("🚨 ระบบเกิดข้อผิดพลาด", "ยังไม่รู้ผลกระทบ ให้ดู log ของ line-billing-bot"))
        detail = record.getMessage().strip() + (f"\n{type(error).__name__}: {error}" if error else "")
        text = (
            f"{title}\n"
            f"ผลกระทบ: {effect}\n"
            f"🕒 {datetime.now(BANGKOK):%d/%m/%Y %H:%M} น.\n"
            f"🔧 รายละเอียดสำหรับผู้ดูแล:\n{detail}"
        )

        # A thread, as errors are logged from the event loop and from worker threads alike.
        # shortcut: one message per error, no rate limit; batch them if an error storm floods the chat.
        threading.Thread(target=_send, args=(text,), daemon=True).start()
