"""
CLI-интерфейс через Rich: выбор режима (файл/ввод текста), прогресс, вывод пути и summary.
"""
import asyncio
import logging
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.prompt import Prompt

from application.orchestrator import DialogProcessingOrchestrator
from config import get_settings
from domain.models import ReportDataModel
from services.ai_processor import process_dialog_with_ai
from services.pdf_generator import generate_pdf
from services.transcriber import transcribe_audio

console = Console()
logger = logging.getLogger(__name__)


def _make_orchestrator() -> DialogProcessingOrchestrator:
    return DialogProcessingOrchestrator(
        transcribe_fn=transcribe_audio,
        process_dialog_fn=process_dialog_with_ai,
        generate_pdf_fn=generate_pdf,
    )


def _get_text_from_file(path: str) -> str:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Файл не найден: {path}")
    return p.read_text(encoding="utf-8", errors="replace").strip()


def _summary_line(report: ReportDataModel) -> str:
    if report.summary:
        return report.summary
    parts = [report.topic, report.main_request[:100] + ("…" if len(report.main_request) > 100 else "")]
    return " | ".join(parts)


def run_cli() -> None:
    """Точка входа CLI: приветствие, выбор режима, запуск оркестратора, вывод результата."""
    console.print(
        Panel(
            "[bold]AI Client Report Generator[/bold]\n"
            "Текст или аудио → анализ ИИ → PDF-отчёт. Режимы: файл с текстом, ввод текста, аудиофайл.",
            title="Добро пожаловать",
            border_style="blue",
        )
    )
    console.print("[1] Текстовый файл с транскрипцией")
    console.print("[2] Ввести текст вручную")
    console.print("[3] Аудиофайл (транскрипция через Whisper)")
    choice = Prompt.ask("Выберите режим", choices=["1", "2", "3"], default="1")

    orchestrator = _make_orchestrator()
    pdf_path: str
    report_data: ReportDataModel

    if choice == "3":
        path_str = Prompt.ask("Путь к аудиофайлу")
        path = Path(path_str).expanduser().resolve()
        if not path.exists():
            console.print(f"[red]Файл не найден: {path}[/red]")
            return
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            t1 = progress.add_task("Транскрипция → анализ → PDF…", total=None)
            try:
                pdf_path, report_data = asyncio.run(orchestrator.process_audio_file(path))
            except Exception as e:
                progress.update(t1, description="Ошибка")
                console.print(f"[red]Ошибка: {e}[/red]")
                logger.exception("CLI processing failed")
                return
    else:
        text: str
        if choice == "1":
            path_str = Prompt.ask("Путь к файлу")
            try:
                text = _get_text_from_file(path_str)
            except FileNotFoundError as e:
                console.print(f"[red]Ошибка: {e}[/red]")
                return
        else:
            console.print("Введите или вставьте текст диалога (завершите пустой строкой или Ctrl+Z+Enter):")
            lines: list[str] = []
            try:
                while True:
                    line = input()
                    lines.append(line)
            except EOFError:
                pass
            text = "\n".join(lines).strip()

        if not text:
            console.print("[red]Текст не введён.[/red]")
            return

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            t1 = progress.add_task("Анализ диалога с помощью ИИ…", total=None)
            try:
                pdf_path, report_data = asyncio.run(orchestrator.process_text(text))
            except Exception as e:
                progress.update(t1, description="Ошибка")
                console.print(f"[red]Ошибка: {e}[/red]")
                logger.exception("CLI processing failed")
                return
            progress.update(t1, description="Генерация PDF-отчёта…")
            progress.advance(t1)

    console.print("[green]Отчёт успешно создан.[/green]")
    console.print(f"Файл: [bold]{pdf_path}[/bold]")
    console.print(Panel(_summary_line(report_data), title="Кратко", border_style="green"))