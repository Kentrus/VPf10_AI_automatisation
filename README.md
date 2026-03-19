# AI Client Report Generator

Генерирует **PDF-отчёты на русском** по диалогам с клиентами. Один и тот же пайплайн доступен в **CLI**, **Telegram-боте** и **боте MAX** (мессенджер MAX).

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

### Переменные окружения

| Переменная | Обязательность | Назначение |
|------------|----------------|------------|
| `OPENAI_API_KEY` | **Да** (везде) | Ключ OpenAI (LLM + Whisper) |
| `TELEGRAM_BOT_TOKEN` | Для `bot.py` | Токен Telegram-бота [@BotFather](https://t.me/BotFather) |
| `MAX_BOT_TOKEN` | Для `max_bot.py` | Токен в кабинете [MAX](https://business.max.ru/self): Чат-боты → Интеграция |

Для **только CLI** достаточно `OPENAI_API_KEY` (токены ботов можно не задавать).

**Telegram (опционально):**

- `TELEGRAM_PROXY` — если `api.telegram.org` недоступен: `http://127.0.0.1:ПОРТ` или `socks5://...` (нужен `aiohttp-socks`).
- `TELEGRAM_REQUEST_TIMEOUT` — таймаут HTTP к Telegram в секундах (при прокси часто 180–300).
- `TELEGRAM_MAX_AUDIO_BYTES` — лимит размера голоса/аудио в байтах (по умолчанию 20 МБ).

**MAX (опционально):**

- `MAX_API_BASE` — базовый URL API (по умолчанию `https://platform-api.max.ru`).
- `MAX_REQUEST_TIMEOUT` — таймаут обычных запросов к API (сек).
- `MAX_UPDATES_TIMEOUT` — long polling для `GET /updates`, 0–90 сек.
- `MAX_MAX_AUDIO_BYTES` / `MAX_MAX_FILE_BYTES` — лимиты аудио и `.txt` (байты).

Полный список с комментариями — в `.env.example`.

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

Если `TELEGRAM_BOT_TOKEN` пустой, скрипт завершится с подсказкой (для MAX используйте `max_bot.py`).

Бот принимает:

- **Голосовое** (`voice`) или **аудио** (`audio`) — транскрипция (Whisper) → анализ → PDF.
- **Аудио как документ** — в том числе **пересланное голосовое**, которое Telegram отдаёт как `document` с `audio/*` или без имени файла (`application/octet-stream` в типичном диапазоне размера).
- **Текст** — только сообщения с типом контента «текст» (не путается с медиа).
- **Документ `.txt`** — текст из файла → анализ → PDF.

Команды: `/start`, `/help`.

Отчёты формируются **на русском языке** (промпт LLM).

### Бот MAX

```bash
python max_bot.py
```

Если `MAX_BOT_TOKEN` пустой, скрипт завершится с подсказкой.

- Транспорт: **long polling** `GET /updates` ([документация MAX Bot API](https://dev.max.ru/docs-api)).
- Поведение как у Telegram: **аудио** / **голос** / **файл с аудио-расширением** → Whisper → PDF; **текст** или **вложение `.txt`** → анализ → PDF; **`/start`**, **`/help`** (текстом).
- **Пересылка:** вложения пересланного сообщения подтягиваются из `link.message` при `link.type` = `forward` или `message_forward` (иначе у исходного сообщения часто пустой `body`, и бот не «видит» голос).
- Перед отправкой в Whisper файл сохраняется с корректным расширением (по `Content-Type` и сигнатуре байтов).

Оркестратор тот же: `application/orchestrator.py` (`process_audio_file`, `process_text`).

### Два бота одновременно

Telegram и MAX — **разные процессы** и разные токены. Можно запустить параллельно в двух терминалах:

```bash
python bot.py
```

```bash
python max_bot.py
```

Общие: код, `.env`, `OPENAI_API_KEY`, каталог `reports/`. Конфликтов по API нет; нагрузка на OpenAI суммируется.

### Отладка

- **`LOG_LEVEL=DEBUG`** в `.env` — больше сообщений в консоль (в MAX — в т.ч. пересылки и объединение вложений).
- Ошибки Whisper «Invalid file format» на стороне MAX обычно связаны с неверным расширением временного файла; в текущей версии суффикс подбирается по заголовкам и magic bytes.

## Архитектура

| Каталог / файлы | Роль |
|-----------------|------|
| `config/` | Настройки (`pydantic-settings`, `.env`) |
| `domain/` | Модели данных (`ReportDataModel` и др.) |
| `services/` | Whisper, анализ диалога (OpenAI), PDF (WeasyPrint → fallback reportlab, кириллица Arial) |
| `application/orchestrator.py` | Единый пайплайн: `process_audio_file()`, `process_text()` |
| `interfaces/cli/` | CLI (Rich) |
| `interfaces/telegram/` | Хендлеры aiogram 3, точка входа `bot.py` |
| `interfaces/max/` | HTTP-клиент MAX API, хендлеры обновлений |
| `max_bot.py` | Точка входа MAX-бота (poll loop) |

Блокирующие шаги (Whisper, PDF) уходят в `asyncio.to_thread()`.

## Критерии готовности

- [x] CLI: три режима (текстовый файл, ввод текста, аудиофайл), прогресс, путь к PDF и summary.
- [x] Telegram: voice/audio, аудио-документы и пересланные голосовые, текст, `.txt`; статусы; PDF.
- [x] MAX: long polling, аудио/файл/пересылка, текст, `.txt`; PDF; общий оркестратор.
- [x] Отчёты на русском; PDF с кириллицей (reportlab/WeasyPrint).
- [x] Прокси и таймаут для Telegram; логирование.
- [x] Конфигурация через `.env`, модульная структура, документация.
