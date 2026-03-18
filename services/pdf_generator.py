"""
Генерация PDF-отчёта из ReportDataModel.
Сначала пробуем WeasyPrint (HTML-шаблон); при недоступности GTK на Windows — fallback на reportlab.
В reportlab регистрируем шрифт Arial из Windows Fonts для корректного отображения кириллицы.
Синхронный — вызов из оркестратора через asyncio.to_thread().
"""
import logging
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from config import get_settings
from domain.models import ReportDataModel

logger = logging.getLogger(__name__)

_WEASYPRINT_AVAILABLE: bool | None = None

# Список путей к TTF-файлам Arial для поиска (Windows и Linux)
_ARIAL_CANDIDATES = [
    Path("C:/Windows/Fonts/arial.ttf"),
    Path("C:/Windows/Fonts/Arial.ttf"),
    Path("/usr/share/fonts/truetype/msttcorefonts/Arial.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
]
_ARIAL_BOLD_CANDIDATES = [
    Path("C:/Windows/Fonts/arialbd.ttf"),
    Path("C:/Windows/Fonts/ArialBD.ttf"),
    Path("/usr/share/fonts/truetype/msttcorefonts/Arial_Bold.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
]

_FONT_REGISTERED = False
_FONT_NAME = "Arial"


def _escape_html(s: str) -> str:
    """Экранирует символы для безопасной вставки в Paragraph reportlab."""
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _find_first(candidates: list[Path]) -> Path | None:
    for p in candidates:
        if p.exists():
            return p
    return None


def _register_cyrillic_font() -> str:
    """
    Регистрирует шрифт с поддержкой кириллицы в reportlab.
    Возвращает имя зарегистрированного шрифта.
    """
    global _FONT_REGISTERED, _FONT_NAME
    if _FONT_REGISTERED:
        return _FONT_NAME

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    regular = _find_first(_ARIAL_CANDIDATES)
    bold = _find_first(_ARIAL_BOLD_CANDIDATES)

    if regular:
        try:
            pdfmetrics.registerFont(TTFont("Arial", str(regular)))
            if bold:
                pdfmetrics.registerFont(TTFont("Arial-Bold", str(bold)))
            _FONT_NAME = "Arial"
            _FONT_REGISTERED = True
            logger.debug("Шрифт Arial зарегистрирован из %s", regular)
            return _FONT_NAME
        except Exception as e:
            logger.warning("Не удалось зарегистрировать Arial: %s", e)

    # Fallback: встроенный Helvetica (latin only) — лучше чем квадраты на ASCII
    _FONT_NAME = "Helvetica"
    _FONT_REGISTERED = True
    return _FONT_NAME


def _weasyprint_available() -> bool:
    """Проверяет, удаётся ли загрузить WeasyPrint (есть GTK/Pango). Вывод WeasyPrint в stderr подавляется."""
    global _WEASYPRINT_AVAILABLE
    if _WEASYPRINT_AVAILABLE is not None:
        return _WEASYPRINT_AVAILABLE
    import io
    import sys
    _stderr = sys.stderr
    sys.stderr = io.StringIO()
    try:
        from weasyprint import HTML  # noqa: F401
        _WEASYPRINT_AVAILABLE = True
    except OSError:
        _WEASYPRINT_AVAILABLE = False
    finally:
        sys.stderr = _stderr
    return _WEASYPRINT_AVAILABLE


def _generate_pdf_reportlab(report_data: ReportDataModel, out_path: Path) -> None:
    """Генерация PDF через reportlab с кириллическим шрифтом (Arial из Windows Fonts)."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    font = _register_cyrillic_font()
    font_bold = f"{font}-Bold" if font == "Arial" else f"{font}-Bold"

    # Если шрифта -Bold нет (например Helvetica), используем обычный
    from reportlab.pdfbase import pdfmetrics
    if font_bold not in pdfmetrics.getRegisteredFontNames():
        font_bold = font

    gray = HexColor("#555555")
    light_gray = HexColor("#888888")

    title_style = ParagraphStyle(
        "ReportTitle",
        fontName=font_bold,
        fontSize=18,
        leading=22,
        spaceAfter=14,
        textColor=HexColor("#111111"),
    )
    heading_style = ParagraphStyle(
        "ReportHeading",
        fontName=font_bold,
        fontSize=12,
        leading=16,
        spaceAfter=4,
        spaceBefore=14,
        textColor=HexColor("#333333"),
    )
    body_style = ParagraphStyle(
        "ReportBody",
        fontName=font,
        fontSize=10,
        leading=14,
        textColor=HexColor("#222222"),
    )
    label_style = ParagraphStyle(
        "ReportLabel",
        fontName=font,
        fontSize=10,
        leading=14,
        textColor=gray,
    )
    meta_style = ParagraphStyle(
        "ReportMeta",
        fontName=font,
        fontSize=8,
        leading=12,
        textColor=light_gray,
    )

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=A4,
        leftMargin=2.5 * cm,
        rightMargin=2.5 * cm,
        topMargin=2.5 * cm,
        bottomMargin=2.5 * cm,
    )

    parts: list = []
    parts.append(Paragraph("Отчёт по диалогу с клиентом", title_style))
    parts.append(Spacer(1, 0.2 * cm))

    if report_data.client_name:
        parts.append(
            Paragraph(f"Клиент: {_escape_html(report_data.client_name)}", label_style)
        )
    parts.append(
        Paragraph(f"Тема: {_escape_html(report_data.topic)}", label_style)
    )
    parts.append(Spacer(1, 0.6 * cm))

    if report_data.summary:
        parts.append(Paragraph("Краткое резюме", heading_style))
        parts.append(
            Paragraph(_escape_html(report_data.summary).replace("\n", "<br/>"), body_style)
        )

    parts.append(Paragraph("Основной запрос", heading_style))
    parts.append(
        Paragraph(_escape_html(report_data.main_request).replace("\n", "<br/>"), body_style)
    )

    parts.append(Paragraph("Настроение / тон", heading_style))
    parts.append(Paragraph(_escape_html(report_data.mood), body_style))

    parts.append(Paragraph("Рекомендуемые следующие шаги", heading_style))
    parts.append(
        Paragraph(_escape_html(report_data.next_steps).replace("\n", "<br/>"), body_style)
    )

    if report_data.priority:
        parts.append(Spacer(1, 0.4 * cm))
        priority_map = {"low": "Низкий", "medium": "Средний", "high": "Высокий"}
        label = priority_map.get(report_data.priority, report_data.priority)
        parts.append(Paragraph(f"Приоритет: {label}", label_style))

    if report_data.tags:
        parts.append(Spacer(1, 0.2 * cm))
        tags_str = ", ".join(_escape_html(t) for t in report_data.tags)
        parts.append(Paragraph(f"Теги: {tags_str}", label_style))

    parts.append(Spacer(1, 1.2 * cm))
    parts.append(
        Paragraph(
            f"Дата генерации: {datetime.now().strftime('%d.%m.%Y %H:%M')}",
            meta_style,
        )
    )

    doc.build(parts)


def generate_pdf(report_data: ReportDataModel) -> str:
    """
    Генерирует PDF, сохраняет в reports/ с именем report_YYYY-MM-DD_HH-MM-SS.pdf.
    Использует WeasyPrint если GTK доступен, иначе — reportlab с Arial (кириллица).
    Возвращает абсолютный путь к файлу.
    """
    settings = get_settings()
    template_dir = settings.template_path()
    reports_dir = settings.reports_path()

    reports_dir.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("report_%Y-%m-%d_%H-%M-%S.pdf")
    out_path = reports_dir / name

    if _weasyprint_available() and template_dir.exists():
        env = Environment(
            loader=FileSystemLoader(str(template_dir)),
            autoescape=select_autoescape(("html",)),
        )
        template = env.get_template("report_template.html")
        html_content = template.render(
            report=report_data,
            generated_at=datetime.now().strftime("%d.%m.%Y %H:%M"),
        )
        from weasyprint import HTML
        HTML(string=html_content, base_url=str(template_dir)).write_pdf(out_path)
        logger.info("PDF сохранён (WeasyPrint): %s", out_path)
    else:
        if not _weasyprint_available():
            logger.info("WeasyPrint недоступен, используется reportlab")
        _generate_pdf_reportlab(report_data, out_path)
        logger.info("PDF сохранён (reportlab): %s", out_path)

    return str(out_path.resolve())
