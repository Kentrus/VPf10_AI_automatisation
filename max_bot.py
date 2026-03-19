"""
Точка входа бота MAX: python max_bot.py
Long polling GET /updates, тот же DialogProcessingOrchestrator, что и в Telegram.
"""
import asyncio
import logging
import sys

from loguru import logger as loguru_logger

from config import get_settings
from interfaces.max.client import MaxBotClient, MaxApiError
from interfaces.max.handlers import dispatch_update

logging.basicConfig(handlers=[], level=logging.INFO)


async def _run_polling() -> None:
    settings = get_settings()
    token = (settings.MAX_BOT_TOKEN or "").strip()

    client = MaxBotClient(
        token,
        base_url=settings.MAX_API_BASE,
        request_timeout=settings.MAX_REQUEST_TIMEOUT,
        updates_timeout=settings.MAX_UPDATES_TIMEOUT,
    )
    await client.open()
    marker: int | None = None
    loguru_logger.info("MAX: long polling… (Ctrl+C — остановка)")
    try:
        while True:
            try:
                updates, next_marker = await client.get_updates(marker=marker)
                for upd in updates:
                    if isinstance(upd, dict):
                        await dispatch_update(client, upd)
                if next_marker is not None:
                    marker = next_marker
            except MaxApiError as e:
                loguru_logger.error("MAX API: {} — пауза 5 с", e)
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                raise
            except Exception:
                loguru_logger.exception("MAX: ошибка цикла опроса, пауза 5 с")
                await asyncio.sleep(5)
    finally:
        await client.close()


def main() -> None:
    try:
        settings = get_settings()
    except Exception as e:
        loguru_logger.error("Ошибка загрузки настроек: {}", e)
        sys.exit(1)

    loguru_logger.remove()
    loguru_logger.add(sys.stderr, level=settings.LOG_LEVEL)
    loguru_logger.info("Настройки загружены (MAX-бот).")

    if not (settings.MAX_BOT_TOKEN or "").strip():
        loguru_logger.error(
            "В .env не задан MAX_BOT_TOKEN. Получите токен: business.max.ru → Чат-боты → Интеграция."
        )
        sys.exit(1)

    try:
        asyncio.run(_run_polling())
    except KeyboardInterrupt:
        loguru_logger.info("Остановка по Ctrl+C.")
    finally:
        loguru_logger.info("MAX-бот завершил работу.")


if __name__ == "__main__":
    main()
