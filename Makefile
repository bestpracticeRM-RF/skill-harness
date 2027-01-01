# Команды разработчика skill-harness. GNU Make, Linux/WSL.

.DEFAULT_GOAL := help

GO ?= go
PYTHON ?= python3
VENV ?= .venv
VENV_PYTHON ?= $(VENV)/bin/python
BIN ?= bin/skill-harness
BIN_ABS := $(abspath $(BIN))
JOURNAL ?= runs/runs.sample.jsonl
REPORT_ARGS ?=

PYTHON_ABS := $(abspath $(VENV_PYTHON))
VENV_STAMP := $(VENV)/.requirements-installed

.PHONY: help setup setup-python setup-go build test validate conflicts check \
	compare vet report test-scale test-match-quality benchmark ci ci-go python-check go-test go-check verify-modules clean

help: ## Показать список команд
	@printf 'Использование: make <цель>\n\nЦели:\n'
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_.-]+:.*## / {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

setup: setup-python setup-go ## Создать .venv, установить зависимости Python и скачать Go-модули

setup-python: $(VENV_STAMP) ## Подготовить .venv и зависимости из requirements.txt

setup-go: ## Скачать Go-модули
	$(GO) mod download

$(VENV_PYTHON):
	"$(PYTHON)" -m venv "$(VENV)"

$(VENV_STAMP): requirements.txt | $(VENV_PYTHON)
	"$(VENV_PYTHON)" -m pip install --disable-pip-version-check -r requirements.txt
	@touch "$@"

build: ## Собрать Go CLI (PHONY: go build использует собственный кеш)
	@target="$(BIN_ABS)"; \
	if [ -L "bin" ]; then \
		echo "ERROR: bin является символической ссылкой; сборка остановлена" >&2; exit 1; \
	fi; \
	if [ -L "$$target" ]; then \
		echo "ERROR: $(BIN) является символической ссылкой; сборка остановлена" >&2; exit 1; \
	fi; \
	dir=$$(dirname "$$target"); \
	while [ "$$dir" != "/" ] && [ "$$dir" != "." ]; do \
		if [ -L "$$dir" ]; then \
			echo "ERROR: каталог $$dir является символической ссылкой; сборка остановлена" >&2; exit 1; \
		fi; \
		dir=$$(dirname "$$dir"); \
	done; \
	mkdir -p "$$(dirname "$$target")"
	"$(GO)" build -o "$(BIN_ABS)" .

vet: setup-go ## Статический анализ Go
	$(GO) vet ./...

go-test: ## Запустить Go-тесты
	$(GO) test ./...

python-check: $(VENV_STAMP) ## Полная приёмка Python-эталона
	"$(VENV_PYTHON)" tools/check.py

go-check: build $(VENV_STAMP) ## Полная приёмка Go CLI
	SKILL_HARNESS_REQUIRE_MAKE=1 PYTHON="$(PYTHON_ABS)" "$(BIN_ABS)" check --root .

validate: build $(VENV_STAMP) ## Строгая валидация контрактов
	PYTHON="$(PYTHON_ABS)" "$(BIN_ABS)" validate --strict --root .

conflicts: build ## Поиск общих и похожих триггеров
	"$(BIN_ABS)" conflicts --root .

test: go-test python-check ## Запустить Go- и Python-тесты

check: go-test go-check python-check compare ## Полная локальная приёмка обеих реализаций

compare: build $(VENV_STAMP) ## Сравнить Go CLI с Python-эталоном
	PYTHON="$(PYTHON_ABS)" "$(VENV_PYTHON)" tests/compare_cli.py "$(BIN_ABS)"

report: build ## Отчёт по журналу (JOURNAL=runs/runs.sample.jsonl)
	"$(BIN_ABS)" report --journal "$(JOURNAL)" $(REPORT_ARGS)

test-scale: build $(VENV_STAMP) ## Масштабные проверки на коллекциях 1/10/50/100 скиллов
	"$(VENV_PYTHON)" tests/scale_cli.py test --go-binary "$(BIN_ABS)"

test-match-quality: build $(VENV_STAMP) ## Качество match на 1000 синтетических запросах и baseline
	GO="$(GO)" "$(VENV_PYTHON)" tests/match_quality.py --go-binary "$(BIN_ABS)"

benchmark: build $(VENV_STAMP) ## Замеры производительности validate/conflicts/brief/report
	"$(VENV_PYTHON)" tests/scale_cli.py benchmark --go-binary "$(BIN_ABS)"

verify-modules: setup-go ## Проверить Go-модули
	$(GO) mod verify

ci: setup verify-modules vet check test-scale test-match-quality ## Полный набор проверок CI

ci-go: verify-modules vet go-test go-check compare test-scale test-match-quality ## Проверки Go-части CI после setup

clean: ## Удалить только известные локальные артефакты сборки
	@if [ -L "bin" ]; then \
		echo "ERROR: bin является символической ссылкой; очистка остановлена" >&2; exit 1; \
	fi
	@if [ -L "bin/skill-harness" ]; then \
		echo "ERROR: bin/skill-harness является символической ссылкой; очистка остановлена" >&2; exit 1; \
	fi
	rm -f -- bin/skill-harness
	-rmdir bin 2>/dev/null
