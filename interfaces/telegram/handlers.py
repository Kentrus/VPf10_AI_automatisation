"""
Хендлеры Telegram-бота: /start, /help, голосовые и аудио.
Одно статусное сообщение с обновлением по этапам, отправка PDF, удаление временного файла.
"""
import logging
import os
import tempfile
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.types import BufferedInputFile, Message
from loguru import logger as log

from application.orchestrator import DialogProcessingOrchestrator
from config import get_settings
from services.ai_processor import process_dialog_with_ai
from services.pdf_generator import generate_pdf
from services.transcriber import transcribe_audio

logger = logging.getLogger(__name__)
router = Router(name="report")


def get_orchestrator() -> DialogProcessingOrchestrator:
    return DialogProcessingOrchestrator(
        transcribe_fn=transcribe_audio,
        process_dialog_fn=process_dialog_with_ai,
        generate_pdf_fn=generate_pdf,
    )


@router.message(F.text.in_(["/start"]))
async def cmd_start(message: Message) -> None:
    log.debug("Команда /start от user_id={}", message.from_user and message.from_user.id)
    await message.answer(
        "Привет! Я генерирую PDF-отчёты по диалогам с клиентами.\n\n"
        "Можно прислать:\n"
        "• голосовое или аудиофайл — транскрибирую и сделаю отчёт;\n"
        "• текст диалога сообщением или файл .txt — проанализирую и пришлю PDF."
    )


@router.message(F.text.in_(["/help"]))
async def cmd_help(message: Message) -> None:
    log.debug("Команда /help от user_id={}", message.from_user and message.from_user.id)
    await message.answer(
        "Как пользоваться:\n"
        "• Голосовое или аудио — пришлите voice/audio, я транскрибирую и сделаю отчёт.\n"
        "• Текст — пришлите текст диалога сообщением, я проанализирую и пришлю PDF.\n"
        "• Текстовый файл — пришлите .txt как документ.\n"
        "Ограничение: аудио до 20 МБ."
    )


# Текстовые документы: допустимые расширения и макс. размер (1 МБ)
_DOCUMENT_TEXT_EXTENSIONS = (".txt", ".text", ".log")
_DOCUMENT_MAX_BYTES = 1 * 1024 * 1024


async def _download_document_and_read_text(bot: Bot, message: Message) -> str | None:
    """Скачивает документ, если это .txt, читает текст. Иначе возвращает None (сообщение пользователю не шлём)."""
    if not message.document:
        return None
    doc = message.document
    if doc.file_size and doc.file_size > _DOCUMENT_MAX_BYTES:
        await message.answer(f"Файл слишком большой (лимит для текста {_DOCUMENT_MAX_BYTES // 1024} КБ).")
        return None
    name = (doc.file_name or "").lower()
    if not any(name.endswith(ext) for ext in _DOCUMENT_TEXT_EXTENSIONS):
        await message.answer("Пришлите текстовый файл с расширением .txt или напишите текст сообщением.")
        return None
    fd, path = tempfile.mkstemp(suffix=".txt")
    try:
        os.close(fd)
        fd = -1
        file = await bot.get_file(doc.file_id)
        await bot.download_file(file.file_path, path)
        text = Path(path).read_text(encoding="utf-8", errors="replace").strip()
        return text if text else None
    except Exception:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if Path(path).exists():
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass


async def _download_voice_or_audio(bot: Bot, message: Message) -> Path | None:
    """Скачивает voice или audio во временный файл. Проверяет размер. Возвращает путь или None."""
    settings = get_settings()
    file_id = None
    if message.voice:
        file_id = message.voice.file_id
    elif message.audio:
        file_id = message.audio.file_id

    if not file_id:
        return None

    file = await bot.get_file(file_id)
    if file.file_size and file.file_size > settings.TELEGRAM_MAX_AUDIO_BYTES:
        await message.answer(
            f"Файл слишком большой (лимит {settings.TELEGRAM_MAX_AUDIO_BYTES // (1024*1024)} МБ)."
        )
        return None

    suffix = ".ogg" if message.voice else ".mp3"
    fd, path = tempfile.mkstemp(suffix=suffix)
    try:
        os.close(fd)
        fd = -1
        await bot.download_file(file.file_path, path)
        return Path(path)
    except Exception:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


@router.message(F.voice | F.audio)
async def handle_voice_or_audio(message: Message, bot: Bot) -> None:
    temp_path: Path | None = None
    status_msg: Message | None = None
    user_id = message.from_user.id if message.from_user else 0
    kind = "голосовое" if message.voice else "аудио"

    async def update_status(text: str) -> None:
        nonlocal status_msg
        if status_msg:
            try:
                await status_msg.edit_text(text)
            except Exception:
                pass

    try:
        log.info("[user_id={}] Получено {} сообщение", user_id, kind)
        status_msg = await message.answer("Принял аудио, начинаю обработку…")
        log.info("[user_id={}] Скачиваю файл…", user_id)
        temp_path = await _download_voice_or_audio(bot, message)
        if not temp_path:
            return
        log.info("[user_id={}] Файл скачан, запускаю пайплайн: транскрипция → ИИ → PDF", user_id)

        await update_status("Транскрибирую…")
        orchestrator = get_orchestrator()
        await update_status("Анализирую диалог…")
        pdf_path, report_data = await orchestrator.process_audio_file(temp_path)
        await update_status("Генерирую отчёт…")

        path = Path(pdf_path)
        log.info("[user_id={}] PDF готов: {}", user_id, path.name)
        doc = BufferedInputFile(path.read_bytes(), filename=path.name)
        caption = report_data.summary or f"Тема: {report_data.topic}"
        await message.answer_document(doc, caption=caption[:1024])
        await update_status("Готово. Отчёт отправлен.")
        log.success("[user_id={}] Отчёт отправлен пользователю", user_id)
    except Exception as e:
        logger.exception("Ошибка обработки голоса/аудио")
        log.error("[user_id={}] Ошибка: {}", user_id, e)
        await message.answer(f"Произошла ошибка при обработке: {e}")
    finally:
        if temp_path and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass  # на Windows файл может быть занят — игнорируем


@router.message(F.document)
async def handle_document(message: Message, bot: Bot) -> None:
    """Обработка документа: если .txt — читаем текст и запускаем тот же пайплайн, что для текста."""
    status_msg: Message | None = None
    user_id = message.from_user.id if message.from_user else 0

    async def update_status(t: str) -> None:
        if status_msg:
            try:
                await status_msg.edit_text(t)
            except Exception:
                pass

    text = await _download_document_and_read_text(bot, message)
    if not text:
        return
    try:
        log.info("[user_id={}] Получен текстовый документ ({} символов)", user_id, len(text))
        status_msg = await message.answer("Принял файл, анализирую диалог…")
        orchestrator = get_orchestrator()
        await update_status("Анализирую диалог…")
        pdf_path, report_data = await orchestrator.process_text(text)
        await update_status("Генерирую отчёт…")

        path = Path(pdf_path)
        log.info("[user_id={}] PDF готов: {}", user_id, path.name)
        doc = BufferedInputFile(path.read_bytes(), filename=path.name)
        caption = report_data.summary or f"Тема: {report_data.topic}"
        await message.answer_document(doc, caption=caption[:1024])
        await update_status("Готово. Отчёт отправлен.")
        log.success("[user_id={}] Отчёт по документу отправлен пользователю", user_id)
    except Exception as e:
        logger.exception("Ошибка обработки документа")
        log.error("[user_id={}] Ошибка: {}", user_id, e)
        await message.answer(f"Произошла ошибка при обработке: {e}")


@router.message(F.text)
async def handle_text(message: Message, bot: Bot) -> None:
    """Обработка текста: тот же пайплайн, что и в CLI (анализ → PDF), без транскрипции."""
    status_msg: Message | None = None
    user_id = message.from_user.id if message.from_user else 0
    text = (message.text or "").strip()

    if not text:
        await message.answer("Пришлите непустой текст диалога для анализа.")
        return

    async def update_status(t: str) -> None:
        if status_msg:
            try:
                await status_msg.edit_text(t)
            except Exception:
                pass

    try:
        log.info("[user_id={}] Получен текст ({} символов)", user_id, len(text))
        status_msg = await message.answer("Принял текст, анализирую диалог…")
        orchestrator = get_orchestrator()
        await update_status("Анализирую диалог…")
        pdf_path, report_data = await orchestrator.process_text(text)
        await update_status("Генерирую отчёт…")

        path = Path(pdf_path)
        log.info("[user_id={}] PDF готов: {}", user_id, path.name)
        doc = BufferedInputFile(path.read_bytes(), filename=path.name)
        caption = report_data.summary or f"Тема: {report_data.topic}"
        await message.answer_document(doc, caption=caption[:1024])
        await update_status("Готово. Отчёт отправлен.")
        log.success("[user_id={}] Отчёт по тексту отправлен пользователю", user_id)
    except Exception as e:
        logger.exception("Ошибка обработки текста")
        log.error("[user_id={}] Ошибка: {}", user_id, e)
        await message.answer(f"Произошла ошибка при обработке: {e}")