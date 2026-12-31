#!/usr/bin/env python3
"""Проверка конфликтов выбора без запуска тестов и проверки ресурсов."""
import sys

import validate_skills


if __name__ == "__main__":
    sys.exit(validate_skills.main(conflicts_only=True))
