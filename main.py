"""
Точка входа CLI: python main.py
"""
import logging
import sys

from loguru import logger as loguru_logger

from config import get_settings
from interfaces.cli.interface import run_cli

# Перехват стандартного logging в loguru для единого лога
logging.basicConfig(handlers=[], level=logging.INFO)
try:
    settings = get_settings()
    log_level = settings.LOG_LEVEL.upper()
except Exception:
    log_level = "INFO"
loguru_logger.remove()
loguru_logger.add(sys.stderr, level=log_level)

if __name__ == "__main__":
    run_cli()
