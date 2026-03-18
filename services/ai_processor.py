"""
Анализ текста диалога с помощью LLM (OpenAI), возврат структурированного ReportDataModel.
Async API, ретраи при сетевых ошибках и при невалидном JSON.
"""
import json
import logging
import re
from typing import Any

from openai import AsyncOpenAI

from config import get_settings
from domain.models import ReportDataModel

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """Ты анализируешь транскрипт диалога с клиентом и формируешь структурированный отчёт.
Важно: весь текст в значениях полей (topic, main_request, mood, next_steps, summary, tags, client_name) пиши строго на русском языке. Отчёт всегда на русском, независимо от языка транскрипта.
Ответь строго одним JSON-объектом (не массивом), без markdown и без пояснений. Ключи полей на латинице.
Если в транскрипте несколько диалогов — сделай один обобщённый отчёт по всей беседе.
Обязательные поля:
- client_name (str или null): имя клиента, если упоминалось
- topic (str): тема разговора
- main_request (str): основной запрос клиента
- mood (str): настроение/тон клиента
- next_steps (str): рекомендуемые следующие шаги (текстом)

Опциональные поля:
- summary (str или null): краткий конспект диалога
- priority ("low" | "medium" | "high" или null)
- tags (list[str]): теги по теме/типу клиента"""


def _extract_json(text: str) -> dict[str, Any] | list[Any] | None:
    """Достаёт JSON из ответа (убирает markdown-обёртку если есть). Возвращает dict или list."""
    text = text.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    if m:
        text = m.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _normalize_to_report_dict(data: dict[str, Any] | list[Any] | None) -> dict[str, Any] | None:
    """Приводит ответ LLM к одному объекту: если передан массив — берёт первый элемент-словарь."""
    if data is None:
        return None
    if isinstance(data, dict):
        return data
    if isinstance(data, list) and len(data) > 0:
        first = data[0]
        if isinstance(first, dict):
            return first
    return None


async def process_dialog_with_ai(text: str) -> ReportDataModel:
    """
    Отправляет текст диалога в LLM, парсит JSON и возвращает ReportDataModel.
    Ретраи при сетевых/429 ошибках; при невалидном JSON — до 2 повторов.
    """
    if not text or not text.strip():
        raise ValueError("Текст диалога пустой")

    settings = get_settings()
    client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)
    user_content = f"Транскрипт диалога:\n\n{text}"

    last_error: Exception | None = None
    for attempt in range(3):
        try:
            response = await client.chat.completions.create(
                model=settings.OPENAI_MODEL,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
                temperature=0.3,
            )
            raw = response.choices[0].message.content
            if not raw:
                raise ValueError("Пустой ответ модели")

            parsed = _extract_json(raw)
            data = _normalize_to_report_dict(parsed)
            if data is None:
                if attempt < 2:
                    user_content += "\n\nВ ответе выше не найден валидный JSON. Ответь только одним JSON-объектом (не массивом), без markdown."
                    continue
                raise ValueError("Не удалось извлечь JSON из ответа модели")

            return ReportDataModel.model_validate(data)
        except Exception as e:
            last_error = e
            # Ретраи только для сетевых/rate limit
            if "rate" in str(e).lower() or "timeout" in str(e).lower() or "connection" in str(e).lower():
                if attempt < 2:
                    import asyncio
                    await asyncio.sleep(2 ** attempt)
                    continue
            raise

    if last_error:
        raise last_error
    raise ValueError("Не удалось обработать диалог")