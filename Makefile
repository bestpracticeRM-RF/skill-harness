# Команды разработчика skill-harness. GNU Make, Linux/WSL.

.DEFAULT_GOAL := help

GO ?= go
PYTHON ?= python3
VENV ?= .venv
VENV_PYTHON ?= $(VENV)/bin/python
BIN ?= bin/skill-harness
JOURNAL ?= runs/runs.sample.jsonl
REPORT_ARGS ?=

GO_FILES := $(wildcard *.go)
EMBED_FILES := tools/runner.py tools/trigger_terms.txt
BUILD_DEPS := $(GO_FILES) go.mod go.sum $(EMBED_FILES)
PYTHON_ABS := $(abspath $(VENV_PYTHON))
VENV_STAMP := $(VENV)/.requirements-installed

.PHONY: help setup setup-python setup-go build test validate conflicts check \
	compare vet report ci ci-go python-check go-test go-check verify-modules clean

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

build: $(BIN) ## Собрать Go CLI в bin/skill-harness

$(BIN): $(BUILD_DEPS)
	@mkdir -p "$(dir $(BIN))"
	"$(GO)" build -o "$(BIN)" .

vet: setup-go ## Статический анализ Go
	$(GO) vet ./...

go-test: ## Запустить Go-тесты
	$(GO) test ./...

python-check: $(VENV_STAMP) ## Полная приёмка Python-эталона
	"$(VENV_PYTHON)" tools/check.py

go-check: $(BIN) $(VENV_STAMP) ## Полная приёмка Go CLI
	PYTHON="$(PYTHON_ABS)" "$(BIN)" check --root .

validate: $(BIN) $(VENV_STAMP) ## Строгая валидация контрактов
	PYTHON="$(PYTHON_ABS)" "$(BIN)" validate --strict --root .

conflicts: $(BIN) ## Поиск общих и похожих триггеров
	"$(BIN)" conflicts --root .

test: go-test python-check ## Запустить Go- и Python-тесты

check: go-test go-check python-check compare ## Полная локальная приёмка обеих реализаций

compare: $(BIN) $(VENV_STAMP) ## Сравнить Go CLI с Python-эталоном
	PYTHON="$(PYTHON_ABS)" "$(VENV_PYTHON)" tests/compare_cli.py "$(BIN)"

report: $(BIN) ## Отчёт по журналу (JOURNAL=runs/runs.sample.jsonl)
	"$(BIN)" report --journal "$(JOURNAL)" $(REPORT_ARGS)

verify-modules: setup-go ## Проверить Go-модули
	$(GO) mod verify

ci: setup verify-modules vet check ## Полный набор проверок CI

ci-go: verify-modules vet go-test go-check compare ## Проверки Go-части CI после setup

clean: ## Удалить только известные локальные артефакты сборки
	rm -f -- bin/skill-harness
	-rmdir bin 2>/dev/null
