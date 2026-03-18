"""
Оркестратор пайплайна: аудио/текст → транскрипция (для аудио) → анализ LLM → PDF.
Async, блокирующие шаги через asyncio.to_thread().
"""
import asyncio
import logging
from pathlib import Path
from typing import Awaitable, Callable

from domain.models import ReportDataModel

logger = logging.getLogger(__name__)


class DialogProcessingOrchestrator:
    """Полный цикл: аудио или текст → PDF. Зависимости передаются в конструкторе."""

    def __init__(
        self,
        *,
        transcribe_fn: Callable[[str], str],
        process_dialog_fn: Callable[[str], Awaitable[ReportDataModel]],
        generate_pdf_fn: Callable[[ReportDataModel], str],
    ):
        self._transcribe = transcribe_fn
        self._process_dialog = process_dialog_fn
        self._generate_pdf = generate_pdf_fn

    async def process_audio_file(self, file_path: str | Path) -> tuple[str, ReportDataModel]:
        """
        Транскрибирует аудио, анализирует диалог, генерирует PDF.
        Возвращает (путь к PDF, report_data для summary).
        """
        path = Path(file_path)
        logger.info("Обработка аудио: %s", path.name)
        text = await asyncio.to_thread(self._transcribe, path)
        if not (text and text.strip()):
            raise ValueError("Транскрипция пуста")
        return await self._text_to_pdf(text)

    async def process_text(self, text: str) -> tuple[str, ReportDataModel]:
        """
        Анализирует текст диалога и генерирует PDF.
        Возвращает (путь к PDF, report_data для summary).
        """
        if not (text and text.strip()):
            raise ValueError("Текст диалога пустой")
        return await self._text_to_pdf(text)

    async def _text_to_pdf(self, text: str) -> tuple[str, ReportDataModel]:
        logger.info("Анализ диалога с помощью ИИ")
        report_data: ReportDataModel = await self._process_dialog(text)
        logger.info("Генерация PDF")
        pdf_path = await asyncio.to_thread(self._generate_pdf, report_data)
        return pdf_path, report_data