# AI Client Report Generator

Генерирует **PDF-отчёты на русском** по диалогам с клиентами. Один и тот же пайплайн доступен в **CLI** и в **Telegram-боте**.

**Вход:** текст диалога (файл или ввод) или аудио/голос → **транскрипция (Whisper**, только для аудио) → **анализ (OpenAI)** → **PDF** (Jinja2 + WeasyPrint или reportlab).

## Установка

1. Клонируйте репозиторий и перейдите в каталог проекта.

2. Создайте виртуальное окружение и установите зависимости:

   ```bash
   python -m venv .venv
   .venv\Scripts\activate   # Windows
   # source .venv/bin/activate  # Linux/macOS
   pip install -r requirements.txt
   ```

3. **Генерация PDF**
   - Без доп. установки на Windows используется **reportlab** (кириллица через Arial из системы). PDF создаётся сразу.
   - Опционально: [WeasyPrint](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html) для рендера из HTML-шаблона — на Windows нужен [GTK3 Runtime](https://github.com/tschoonj/GTK-for-Windows-Runtime-Environment-Installer/releases); на Linux/macOS — зависимости из документации WeasyPrint. Если WeasyPrint недоступен, автоматически используется reportlab.

4. Настройте окружение — скопируйте `.env.example` в `.env` и заполните:

   ```bash
   copy .env.example .env   # Windows
   # cp .env.example .env   # Linux/macOS
   ```

   **Обязательно:**
   - `OPENAI_API_KEY` — ключ OpenAI
   - `TELEGRAM_BOT_TOKEN` — токен бота (для режима бота)

   **Если Telegram недоступен (блокировки, таймауты):**
   - `TELEGRAM_PROXY=http://127.0.0.1:ПОРТ` (HTTP) или `TELEGRAM_PROXY=socks5://хост:порт` (SOCKS5). Требуется `aiohttp-socks`.
   - `TELEGRAM_REQUEST_TIMEOUT=180` (или 300) — таймаут запросов в секундах.

## Запуск

### CLI

```bash
python main.py
```

Запуск из корня проекта. Доступны три режима:

1. **Текстовый файл** — путь к `.txt` с транскрипцией.
2. **Ввод текста вручную** — вставка/ввод текста в консоль.
3. **Аудиофайл** — путь к аудио; транскрипция через Whisper, затем анализ и PDF.

Результат: PDF в каталоге `reports/`, путь и краткое резюме в консоли.

### Telegram-бот

```bash
python bot.py
```

В консоли отображаются этапы запуска и обработки запросов. Бот принимает:

- **Голосовое сообщение** или **аудиофайл** — скачивает, транскрибирует (Whisper), анализирует, отправляет PDF.
- **Текст сообщением** — анализирует и отправляет PDF.
- **Документ .txt** — скачивает файл, читает текст, анализирует и отправляет PDF.

Отчёты формируются **на русском языке** (настройка в промпте LLM).

## Архитектура

- **config/** — настройки (pydantic-settings, `.env`).
- **domain/** — модели данных (`ReportDataModel` и др.).
- **services/** — транскрибация (Whisper), анализ диалога (OpenAI), генерация PDF (WeasyPrint с fallback на reportlab, кириллица через Arial).
- **application/** — оркестратор пайплайна: `process_audio_file()` и `process_text()`; один и тот же код для CLI и бота.
- **interfaces/** — CLI (Rich) и хендлеры Telegram (aiogram 3).

Пайплайн общий: оркестратор вызывает сервисы; блокирующие вызовы (Whisper, генерация PDF) выполняются в потоке через `asyncio.to_thread()`.

## Критерии готовности

- [x] CLI: три режима (текстовый файл, ввод текста, аудиофайл), прогресс, путь к PDF и summary.
- [x] Бот: приём voice/audio, текста и документа .txt; статус по шагам, отправка PDF.
- [x] Отчёты на русском; PDF с кириллицей (reportlab/WeasyPrint).
- [x] Прокси и таймаут для Telegram; пошаговое логирование.
- [x] Конфигурация через `.env`, модульная структура, README.
