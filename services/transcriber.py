"""
Транскрибация аудио через OpenAI Whisper API.
Синхронный API — вызов из оркестратора через asyncio.to_thread().
"""
import logging
from pathlib import Path

from openai import OpenAI

from config import get_settings

logger = logging.getLogger(__name__)


def transcribe_audio(file_path: str | Path) -> str:
    """
    Транскрибирует аудиофайл через Whisper API.
    Возвращает текст. Язык из настроек (WHISPER_LANGUAGE).
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Аудиофайл не найден: {path}")

    settings = get_settings()
    client = OpenAI(api_key=settings.OPENAI_API_KEY)

    logger.info("Транскрибация аудио: %s", path.name)
    with open(path, "rb") as f:
        response = client.audio.transcriptions.create(
            model=settings.WHISPER_MODEL,
            file=f,
            language=settings.WHISPER_LANGUAGE,
        )

    text = response.text if hasattr(response, "text") else str(response)
    logger.info("Транскрипция получена, длина: %d символов", len(text))
    return text
