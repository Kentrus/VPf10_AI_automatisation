"""
Обработка обновлений MAX: message_created, bot_started.
Поведение как у Telegram: текст, .txt, аудио → тот же DialogProcessingOrchestrator → PDF.
"""
from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

from loguru import logger as log

from application.orchestrator import DialogProcessingOrchestrator
from config import Settings, get_settings
from interfaces.max.client import MaxBotClient
from services.ai_processor import process_dialog_with_ai
from services.pdf_generator import generate_pdf
from services.transcriber import transcribe_audio

logger = logging.getLogger(__name__)

_TEXT_START = (
    "Привет! Я генерирую PDF-отчёты по диалогам с клиентами.\n\n"
    "Можно прислать:\n"
    "• голосовое или аудиофайл — транскрибирую и сделаю отчёт;\n"
    "• текст диалога сообщением или файл .txt — проанализирую и пришлю PDF."
)
_TEXT_HELP = (
    "Как пользоваться:\n"
    "• Голосовое или аудио — пришлите вложение, я транскрибирую и сделаю отчёт.\n"
    "• Текст — пришлите текст диалога сообщением, я проанализирую и пришлю PDF.\n"
    "• Текстовый файл — пришлите .txt как вложение.\n"
    "Ограничение: аудио до 20 МБ."
)

_DOCUMENT_TEXT_EXTENSIONS = (".txt", ".text", ".log")

# Аудио как type=file (пересланное голосовое в MAX может быть file, не audio)
_AUDIO_AS_FILE_EXTENSIONS = (
    ".ogg",
    ".opus",
    ".mp3",
    ".m4a",
    ".wav",
    ".flac",
    ".webm",
    ".mpga",
    ".mpeg",
    ".oga",
    ".mp4",
)

# Расширения, которые принимает OpenAI Whisper (по документации API)
_WHISPER_SUFFIXES = frozenset(
    {".flac", ".m4a", ".mp3", ".mp4", ".mpeg", ".mpga", ".oga", ".ogg", ".wav", ".webm"}
)


def _normalize_mime(mime: str | None) -> str:
    if not mime:
        return ""
    return mime.split(";")[0].strip().lower()


def _audio_suffix_for_whisper(content_type: str | None, data: bytes) -> str:
    """Подбирает суффикс файла для transcribe: сначала Content-Type, затем сигнатура."""
    ct = _normalize_mime(content_type)
    by_mime: dict[str, str] = {
        "audio/ogg": ".ogg",
        "audio/opus": ".ogg",
        "application/ogg": ".ogg",
        "audio/mpeg": ".mp3",
        "audio/mp3": ".mp3",
        "audio/mp4": ".m4a",
        "audio/x-m4a": ".m4a",
        "audio/webm": ".webm",
        "audio/wav": ".wav",
        "audio/x-wav": ".wav",
        "audio/flac": ".flac",
        "audio/x-flac": ".flac",
        "audio/mpga": ".mpga",
        "video/mp4": ".mp4",
        "application/octet-stream": "",  # уточним по magic
    }
    if ct in by_mime and by_mime[ct]:
        return by_mime[ct]

    if len(data) >= 4 and data[:4] == b"OggS":
        return ".ogg"
    if len(data) >= 3 and data[:3] == b"ID3":
        return ".mp3"
    if len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0:
        return ".mp3"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return ".m4a"
    if len(data) >= 4 and data[:4] == b"RIFF" and len(data) >= 12 and data[8:12] == b"WAVE":
        return ".wav"
    if len(data) >= 4 and data[:4] == b"fLaC":
        return ".flac"
    if len(data) >= 4 and data[:4] == b"\x1aE\xdf\xa3":
        return ".webm"

    # Часто голосовые в мессенджерах — Ogg Opus
    log.warning(
        "MAX: не удалось определить формат аудио (Content-Type={!r}), пробуем .ogg",
        content_type,
    )
    return ".ogg"


def _effective_text_and_attachments(message: dict) -> tuple[str, list[dict]]:
    """
    Текст и вложения с учётом пересылки: в MAX пересланное голосовое часто лежит в
    link.message (type=forward), а body основного сообщения пустой.
    """
    body = message.get("body") or {}
    text = (body.get("text") or "").strip()
    atts: list[dict] = [a for a in (body.get("attachments") or []) if isinstance(a, dict)]

    link = message.get("link")
    if not isinstance(link, dict):
        return text, atts
    ltype = str(link.get("type") or "").lower()
    if ltype not in ("forward", "message_forward"):
        return text, atts

    inner = link.get("message")
    if not isinstance(inner, dict):
        return text, atts

    # В спецификации — MessageBody; в ответе API иногда полный Message с вложенным body
    inner_body = inner
    if "attachments" not in inner and isinstance(inner.get("body"), dict):
        inner_body = inner["body"]

    inner_atts = [a for a in (inner_body.get("attachments") or []) if isinstance(a, dict)]
    inner_text = (inner_body.get("text") or "").strip()

    if inner_atts:
        log.debug("MAX: пересылка (link.type={!r}), вложений во внутреннем сообщении: {}", link.get("type"), len(inner_atts))

    # Сначала вложения пересланного сообщения (там голос/аудио)
    atts = inner_atts + atts
    if inner_text and not text:
        text = inner_text
    return text, atts


def _is_audio_file_attachment(att: dict) -> bool:
    if att.get("type") != "file":
        return False
    name = (att.get("filename") or "").lower()
    return any(name.endswith(ext) for ext in _AUDIO_AS_FILE_EXTENSIONS)


def _pick_audio_attachment(attachments: list[dict]) -> dict | None:
    """Сначала type=audio, иначе file с аудио-расширением."""
    for a in attachments:
        if a.get("type") == "audio":
            return a
    for a in attachments:
        if _is_audio_file_attachment(a):
            return a
    return None


def _pick_txt_file_attachment(attachments: list[dict]) -> dict | None:
    for a in attachments:
        if a.get("type") != "file":
            continue
        name = (a.get("filename") or "file.txt").lower()
        if any(name.endswith(ext) for ext in _DOCUMENT_TEXT_EXTENSIONS):
            return a
    return None


def get_orchestrator() -> DialogProcessingOrchestrator:
    return DialogProcessingOrchestrator(
        transcribe_fn=transcribe_audio,
        process_dialog_fn=process_dialog_with_ai,
        generate_pdf_fn=generate_pdf,
    )


def _reply_targets(message: dict) -> dict:
    """Куда отвечать: в группе/канале — chat_id, в диалоге — user_id отправителя."""
    recipient = message.get("recipient") or {}
    chat_type = recipient.get("chat_type")
    chat_id = recipient.get("chat_id")
    if chat_type in ("chat", "channel") and chat_id is not None:
        return {"chat_id": int(chat_id)}
    sender = message.get("sender") or {}
    uid = sender.get("user_id")
    if uid is None:
        raise ValueError("message без sender.user_id")
    return {"user_id": int(uid)}


def _message_body_mid(message: dict) -> str | None:
    body = message.get("body") or {}
    mid = body.get("mid")
    return str(mid) if mid is not None else None


def _sent_message_mid(sent: dict) -> str | None:
    return _message_body_mid(sent)


async def _send_status(client: MaxBotClient, targets: dict, text: str) -> str | None:
    msg = await client.send_message(text=text, **targets)
    return _sent_message_mid(msg)


async def _edit_status(client: MaxBotClient, status_mid: str | None, text: str) -> None:
    if not status_mid:
        return
    try:
        await client.edit_message(status_mid, text=text)
    except Exception:
        pass


async def _send_pdf(
    client: MaxBotClient,
    targets: dict,
    pdf_path: Path,
    caption: str,
) -> None:
    data = pdf_path.read_bytes()
    token = await client.upload_file_token(data, pdf_path.name)
    attachments = [{"type": "file", "payload": {"token": token}}]
    cap = (caption or "Отчёт")[:4000]
    await client.send_message(text=cap, attachments=attachments, **targets)


async def handle_bot_started(client: MaxBotClient, update: dict) -> None:
    user = update.get("user") or {}
    uid = user.get("user_id")
    if uid is None:
        return
    log.debug("MAX bot_started user_id={}", uid)
    await client.send_message(user_id=int(uid), text=_TEXT_START)


async def handle_message_created(client: MaxBotClient, settings: Settings, update: dict) -> None:
    message = update.get("message")
    if not isinstance(message, dict):
        return
    sender = message.get("sender") or {}
    if sender.get("is_bot"):
        return

    try:
        targets = _reply_targets(message)
    except ValueError:
        log.warning("MAX: не удалось определить получателя ответа: {}", message)
        return

    user_id = sender.get("user_id", 0)
    raw_text, attachments = _effective_text_and_attachments(message)

    audio_att = _pick_audio_attachment(attachments)
    if audio_att:
        log.debug("MAX: обработка аудио (в т.ч. из пересылки), тип вложения={}", audio_att.get("type"))
        await _pipeline_audio(client, settings, targets, user_id, audio_att)
        return

    file_att = _pick_txt_file_attachment(attachments)
    if file_att:
        ok = await _pipeline_file_txt(client, settings, targets, user_id, file_att)
        if ok:
            return

    if raw_text.lower() in ("/start", "start"):
        await client.send_message(text=_TEXT_START, **targets)
        return
    if raw_text.lower() in ("/help", "help"):
        await client.send_message(text=_TEXT_HELP, **targets)
        return

    if not raw_text:
        if attachments:
            await client.send_message(
                text="Вложение не поддерживается. Пришлите аудио/голос, текст или файл .txt.",
                **targets,
            )
        else:
            await client.send_message(
                text="Пришлите текст диалога, файл .txt или аудиовложение.",
                **targets,
            )
        return

    await _pipeline_plain_text(client, targets, user_id, raw_text)


async def _pipeline_audio(
    client: MaxBotClient,
    settings: Settings,
    targets: dict,
    user_id: int,
    audio_att: dict,
) -> None:
    payload = audio_att.get("payload") or {}
    url = payload.get("url")
    if not url:
        await client.send_message(text="Не удалось получить ссылку на аудио.", **targets)
        return
    size = int(audio_att.get("size") or payload.get("size") or 0)
    if size and size > settings.MAX_MAX_AUDIO_BYTES:
        await client.send_message(
            text=f"Файл слишком большой (лимит {settings.MAX_MAX_AUDIO_BYTES // (1024 * 1024)} МБ).",
            **targets,
        )
        return

    status_mid: str | None = None
    temp_path: Path | None = None
    try:
        log.info("[MAX user_id={}] аудио-вложение", user_id)
        status_mid = await _send_status(client, targets, "Принял аудио, начинаю обработку…")
        data, ctype = await client.download_by_url(str(url))
        if len(data) > settings.MAX_MAX_AUDIO_BYTES:
            await _edit_status(client, status_mid, "Файл слишком большой.")
            return

        suffix = _audio_suffix_for_whisper(ctype, data)
        if suffix not in _WHISPER_SUFFIXES:
            suffix = ".ogg"
        fd, path_str = tempfile.mkstemp(suffix=suffix)
        os.close(fd)
        temp_path = Path(path_str)
        temp_path.write_bytes(data)

        await _edit_status(client, status_mid, "Транскрибирую…")
        orch = get_orchestrator()
        await _edit_status(client, status_mid, "Анализирую диалог…")
        pdf_path_s, report_data = await orch.process_audio_file(temp_path)
        await _edit_status(client, status_mid, "Генерирую отчёт…")

        path = Path(pdf_path_s)
        caption = report_data.summary or f"Тема: {report_data.topic}"
        await _send_pdf(client, targets, path, caption)
        await _edit_status(client, status_mid, "Готово. Отчёт отправлен.")
        log.success("[MAX user_id={}] отчёт по аудио отправлен", user_id)
    except Exception as e:
        logger.exception("MAX: ошибка аудио")
        log.error("[MAX user_id={}] {}", user_id, e)
        await client.send_message(text=f"Произошла ошибка при обработке: {e}", **targets)
    finally:
        if temp_path and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


async def _pipeline_file_txt(
    client: MaxBotClient,
    settings: Settings,
    targets: dict,
    user_id: int,
    file_att: dict,
) -> bool:
    """Возвращает True, если вложение обработано как .txt."""
    filename = (file_att.get("filename") or "file.txt").lower()
    if not any(filename.endswith(ext) for ext in _DOCUMENT_TEXT_EXTENSIONS):
        await client.send_message(
            text="Пришлите текстовый файл с расширением .txt или напишите текст сообщением.",
            **targets,
        )
        return True

    size = int(file_att.get("size") or 0)
    if size and size > settings.MAX_MAX_FILE_BYTES:
        await client.send_message(
            text=f"Файл слишком большой (лимит для текста {settings.MAX_MAX_FILE_BYTES // 1024} КБ).",
            **targets,
        )
        return True

    payload = file_att.get("payload") or {}
    url = payload.get("url")
    if not url:
        await client.send_message(text="Не удалось получить ссылку на файл.", **targets)
        return True

    status_mid: str | None = None
    try:
        log.info("[MAX user_id={}] файл .txt", user_id)
        status_mid = await _send_status(client, targets, "Принял файл, анализирую диалог…")
        data, _ctype = await client.download_by_url(str(url))
        if len(data) > settings.MAX_MAX_FILE_BYTES:
            await _edit_status(client, status_mid, "Файл слишком большой.")
            return True
        text = data.decode("utf-8", errors="replace").strip()
        if not text:
            await _edit_status(client, status_mid, "В файле нет текста.")
            return True

        orch = get_orchestrator()
        await _edit_status(client, status_mid, "Анализирую диалог…")
        pdf_path_s, report_data = await orch.process_text(text)
        await _edit_status(client, status_mid, "Генерирую отчёт…")
        path = Path(pdf_path_s)
        caption = report_data.summary or f"Тема: {report_data.topic}"
        await _send_pdf(client, targets, path, caption)
        await _edit_status(client, status_mid, "Готово. Отчёт отправлен.")
        log.success("[MAX user_id={}] отчёт по файлу отправлен", user_id)
    except Exception as e:
        logger.exception("MAX: ошибка файла")
        log.error("[MAX user_id={}] {}", user_id, e)
        await client.send_message(text=f"Произошла ошибка при обработке: {e}", **targets)
    return True  # вложение file уже обработано (или ответили об ошибке формата)


async def _pipeline_plain_text(client: MaxBotClient, targets: dict, user_id: int, text: str) -> None:
    status_mid: str | None = None
    try:
        log.info("[MAX user_id={}] текст ({} символов)", user_id, len(text))
        status_mid = await _send_status(client, targets, "Принял текст, анализирую диалог…")
        orch = get_orchestrator()
        await _edit_status(client, status_mid, "Анализирую диалог…")
        pdf_path_s, report_data = await orch.process_text(text)
        await _edit_status(client, status_mid, "Генерирую отчёт…")
        path = Path(pdf_path_s)
        caption = report_data.summary or f"Тема: {report_data.topic}"
        await _send_pdf(client, targets, path, caption)
        await _edit_status(client, status_mid, "Готово. Отчёт отправлен.")
        log.success("[MAX user_id={}] отчёт по тексту отправлен", user_id)
    except Exception as e:
        logger.exception("MAX: ошибка текста")
        log.error("[MAX user_id={}] {}", user_id, e)
        await client.send_message(text=f"Произошла ошибка при обработке: {e}", **targets)


async def dispatch_update(client: MaxBotClient, update: dict) -> None:
    settings = get_settings()
    utype = update.get("update_type")
    if utype == "bot_started":
        await handle_bot_started(client, update)
    elif utype == "message_created":
        await handle_message_created(client, settings, update)
    else:
        log.debug("MAX: пропуск update_type={}", utype)
