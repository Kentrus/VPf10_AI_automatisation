"""
Pydantic-модели для структурированного отчёта по диалогу с клиентом.
Используются при ответе LLM и при генерации PDF.
"""
from typing import Literal

from pydantic import BaseModel, Field


class ReportDataModel(BaseModel):
    """Модель отчёта по диалогу с клиентом."""

    client_name: str | None = Field(default=None, description="Имя клиента")
    topic: str = Field(..., description="Тема диалога")
    main_request: str = Field(..., description="Основной запрос клиента")
    mood: str = Field(..., description="Настроение/тон клиента")
    next_steps: str = Field(..., description="Рекомендуемые следующие шаги")

    # Опциональные расширенные поля
    summary: str | None = Field(default=None, description="Краткий конспект диалога")
    priority: Literal["low", "medium", "high"] | None = Field(
        default=None,
        description="Приоритет",
    )
    tags: list[str] = Field(default_factory=list, description="Теги по теме/типу клиента")
