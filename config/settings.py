"""
Конфигурация приложения через pydantic-settings.
Загружает переменные из .env и валидирует при импорте.
"""
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Обязательные секреты
    OPENAI_API_KEY: str = Field(..., min_length=1, description="OpenAI API key")
    TELEGRAM_BOT_TOKEN: str = Field(..., min_length=1, description="Telegram bot token")

    # Модели
    OPENAI_MODEL: str = Field(default="gpt-4.1-mini", description="Model for dialog analysis")
    WHISPER_MODEL: str = Field(default="whisper-1", description="Whisper model for transcription")
    WHISPER_LANGUAGE: str = Field(default="ru", description="Whisper transcription language")

    # Пути (относительно корня проекта)
    REPORTS_DIR: str = Field(default="reports", description="Directory for generated PDFs")
    TEMPLATE_DIR: str = Field(default="templates", description="Directory for Jinja2 templates")

    # Окружение и логи
    ENV: Literal["dev", "prod"] = Field(default="dev", description="Environment")
    LOG_LEVEL: str = Field(default="INFO", description="Logging level")

    # Бот: лимит размера аудио (байты), 20 MB по умолчанию
    TELEGRAM_MAX_AUDIO_BYTES: int = Field(
        default=20 * 1024 * 1024,
        ge=0,
        description="Max audio file size for Telegram bot (bytes)",
    )

    # Прокси для запросов к api.telegram.org (если заблокирован). Примеры:
    # http://127.0.0.1:7890
    # socks5://user:pass@host:port
    TELEGRAM_PROXY: str = Field(default="", description="Proxy URL for Telegram Bot API")

    # Таймаут запросов к Telegram API (секунды). При прокси ставьте 180–300.
    TELEGRAM_REQUEST_TIMEOUT: float = Field(default=180.0, ge=10, description="Request timeout for Telegram API")

    def reports_path(self, project_root: Path | None = None) -> Path:
        root = project_root or Path(__file__).resolve().parent.parent
        return root / self.REPORTS_DIR

    def template_path(self, project_root: Path | None = None) -> Path:
        root = project_root or Path(__file__).resolve().parent.parent
        return root / self.TEMPLATE_DIR


def get_settings() -> Settings:
    """Возвращает единственный экземпляр настроек (ленивая валидация при первом обращении)."""
    return Settings()
