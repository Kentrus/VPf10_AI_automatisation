"""
Точка входа Telegram-бота: python bot.py
"""
import asyncio
import logging
import sys
from collections.abc import AsyncGenerator
from typing import Any

from aiohttp import ClientTimeout
from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from loguru import logger as loguru_logger

from config import get_settings
from interfaces.telegram.handlers import router

logging.basicConfig(handlers=[], level=logging.INFO)


class LongTimeoutSession(AiohttpSession):
    """Сессия с увеличенным таймаутом; connect и total заданы явно для прокси (getUpdates и загрузка файлов)."""

    async def make_request(self, bot: Bot, method, timeout: int | None = None):
        """Как в базе, но timeout передаём как ClientTimeout(connect=..., total=...) для медленного прокси."""
        from aiogram.methods.base import TelegramType
        session = await self.create_session()
        url = self.api.api_url(token=bot.token, method=method.__api_method__)
        form = self.build_form_data(bot=bot, method=method)
        sec = int(timeout if timeout is not None else self.timeout)
        timeout_obj = ClientTimeout(total=sec, connect=sec, sock_connect=sec)
        try:
            async with session.post(url, data=form, timeout=timeout_obj) as resp:
                raw_result = await resp.text()
                status_code = resp.status
        except asyncio.TimeoutError as e:
            from aiogram.exceptions import TelegramNetworkError
            raise TelegramNetworkError(method=method, message="Request timeout error") from e
        except Exception as e:
            from aiogram.exceptions import TelegramNetworkError
            raise TelegramNetworkError(method=method, message=f"{type(e).__name__}: {e}") from e
        response = self.check_response(bot=bot, method=method, status_code=status_code, content=raw_result)
        from typing import cast
        return cast(TelegramType, response.result)

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int | None = None,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes, None]:
        sec = int(timeout if timeout is not None else self.timeout)
        # Явно задаём connect и total, иначе aiohttp по умолчанию обрывает SSL-handshake через ~60 с
        timeout_obj = ClientTimeout(total=sec, connect=sec, sock_connect=sec)
        session = await self.create_session()
        if headers is None:
            headers = {}
        async with session.get(
            url,
            timeout=timeout_obj,
            headers=headers,
            raise_for_status=raise_for_status,
        ) as resp:
            async for chunk in resp.content.iter_chunked(chunk_size):
                yield chunk


def main() -> None:
    try:
        settings = get_settings()
    except Exception as e:
        loguru_logger.error("Ошибка загрузки настроек: {}", e)
        sys.exit(1)

    loguru_logger.remove()
    loguru_logger.add(sys.stderr, level=settings.LOG_LEVEL)
    loguru_logger.info("Настройки загружены.")

    if not settings.TELEGRAM_BOT_TOKEN or not settings.TELEGRAM_BOT_TOKEN.strip():
        loguru_logger.error("В .env не задан TELEGRAM_BOT_TOKEN. Для Telegram: укажите токен бота. Для MAX: запускайте max_bot.py")
        sys.exit(1)

    loguru_logger.info("Запуск бота…")
    dp = Dispatcher()
    dp.include_router(router)

    timeout = settings.TELEGRAM_REQUEST_TIMEOUT
    if settings.TELEGRAM_PROXY and settings.TELEGRAM_PROXY.strip():
        session = LongTimeoutSession(proxy=settings.TELEGRAM_PROXY.strip(), timeout=timeout)
        loguru_logger.info("Прокси включён, таймаут запросов: {} с", timeout)
    else:
        session = LongTimeoutSession(timeout=timeout)
    bot = Bot(token=settings.TELEGRAM_BOT_TOKEN, session=session)

    async def run() -> None:
        loguru_logger.info("Подключение к Telegram API…")

        async def log_ready() -> None:
            await asyncio.sleep(1.5)
            loguru_logger.success("Бот запущен. Ожидаю голосовые/аудио (Ctrl+C — остановка)")

        asyncio.create_task(log_ready())
        await dp.start_polling(bot)
        loguru_logger.info("Polling остановлен.")

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        loguru_logger.info("Остановка по Ctrl+C.")
    finally:
        loguru_logger.info("Бот завершил работу.")


if __name__ == "__main__":
    main()