# skill-harness

`skill-harness` — локальный CLI для проверки, подбора и сравнения скиллов (файлов `SKILL.md` с контрактом во front-matter). Подбор через `match` только находит кандидатов в локальных файлах и **не запускает** выбранный скилл и не разрешает его действия. Инструменты не вызывают модели, не подключаются к кластеру и не отправляют запросы или журнал наружу; сеть может понадобиться при установке зависимостей (`git clone`, `go mod download`, `pip`).

[![CI](https://github.com/bestpracticeRM-RF/skill-harness/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/bestpracticeRM-RF/skill-harness/actions/workflows/ci.yml) · [`Go 1.23+`](go.mod) · [`MIT`](LICENSE) · [CLI 0.5.2](CHANGELOG.md#052-влито-в-main-через-pr-8)

[Быстрый старт](#быстрый-старт) · [Мои скиллы в отдельном Git-репозитории](docs/external-repository.md) · [Команды](docs/cli.md)

![Условная схема подбора скилла: запрос match расходится тремя маршрутами к файлам, один выбран сплошной линией и отмечен галочкой](docs/assets/skill-harness.svg)

## Быстрый старт

```bash
git clone https://github.com/bestpracticeRM-RF/skill-harness.git
cd skill-harness
go build -o bin/skill-harness .
./bin/skill-harness match "проверь тег образа в рендере"
```

```text
matched (1/1)
1. example-check-image-tag [100%] exact_trigger v4 effects=none
```

Строка `matched (1/1)` говорит, что найден один подходящий кандидат ([example-check-image-tag](skills/example-check-image-tag/SKILL.md) версии `4`, точное совпадение с `triggers` на 100% — `exact_trigger`, класс эффектов `none`), и ни скилл, ни его скрипт не запускались. Что означает ответ `no_match` и как его разобрать, показано по ссылке [Если совпадений нет](docs/cli.md#match).

Для сборки нужен Go 1.23 или новее по [go.mod](go.mod); Make и Python для сборки и `match` не требуются. Баннер выше — условная иллюстрация выбора одного маршрута: число файлов на нём не отражает размер встроенной коллекции (в `skills/` сейчас один пример).

В Windows PowerShell соберите бинарник командой `go build -o bin/skill-harness.exe .` и запускайте как `.\bin\skill-harness.exe`. Чтобы проверить **свой** Git-репозиторий со скиллами без переноса файлов в этот проект, идите в [Мои скиллы в отдельном Git-репозитории](docs/external-repository.md).

## Жизненный цикл скилла

```mermaid
flowchart TD
    A["Контракт"] --> B["Проверки"]
    B --> C["Ревью"]
    C -->|"Доработать"| A
    C -->|"Принять"| D["Принятая версия"]
```

Если схема выше не отрисовалась, её смысл словами: **Контракт → Проверки → Ревью**, дальше человек выбирает одну из двух ветвей — **«Доработать»** возвращает к контракту, **«Принять»** ведёт к принятой версии. Полный текстовый разбор и проход по командам — в руководстве [один скилл от запроса до ревью](docs/workflow.md).

- **Контракт** — границы задаются во front-matter `SKILL.md` по шаблону [kit/PROMPT.md](kit/PROMPT.md) и правилам [kit/AUTHORING.md](kit/AUTHORING.md), схема — в [docs/contracts.md](docs/contracts.md#схема).
- **Проверки** — `validate`, `conflicts`, `check` и сравнение с базой `diff` сверяют контракт, ссылки, ресурсы и [kit/REGRESS.md](kit/REGRESS.md), а `match` помогает проверить выбор по триггерам и `not_for`.
- **Ревью (решает человек)** — по [kit/REVIEW.md](kit/REVIEW.md) разбираются подсказки `REVIEW` и ручные случаи. «Доработать» ведёт через [kit/REVISE.md](kit/REVISE.md) обратно к контракту; при «Принять» у существующего скилла `version` растёт на 1 (новый начинают с 1), а итог записывают в Git и журнал.

## Проверка скиллов

Все восемь команд работают с локальными данными; `validate`, `conflicts`, `match` и `diff` ничего не пишут ни в коллекцию, ни в журнал. Справочник с флагами, нужными файлами, кодами возврата и дословными ошибками — в [docs/cli.md](docs/cli.md).

| Задача | Команда | Подробнее |
|---|---|---|
| Проверить контракты, ссылки, ресурсы и REGRESS | `validate` | [`--strict` и `--no-regress`](docs/cli.md#validate) |
| Найти общие и похожие триггеры (`ERROR` и `REVIEW`) | `conflicts` | [Ошибки, `REVIEW` и `not_for`](docs/cli.md#conflicts) |
| Найти скилл по фразе (`matched` / `ambiguous` / `no_match`) | `match` | [Статусы, JSON и `--top`](docs/cli.md#match) |
| Сравнить скиллы между двумя коммитами Git | `diff` | [Ревизии и версии скилла](docs/cli.md#diff) |
| Строго проверить и запустить unittest | `check` | [Отличие от `validate`](docs/cli.md#check) |
| Добавить одну обезличенную запись в журнал JSONL | `log` | [Поля и запись журнала](docs/cli.md#log) |
| Показать статистику по версиям скилла из журнала | `report` | [Фильтры, окно и JSON](docs/cli.md#report) |
| Собрать задание на пересмотр текущей версии | `brief` | [Отбор прогонов и REGRESS](docs/cli.md#brief) |

**`validate` против `check`:**

- `validate` читает контракты, проверяет ссылки, ресурсы и таблицу регрессий, а синтаксис `.py` из `checks` разбирает через Python `ast.parse` без исполнения. Если Python не найден, выводится `WARN` (с `--strict` любой `WARN` даёт код `1`).
- `check` делает строгую валидацию без `--no-regress` и запускает Python unittest из `tests/`, сверяя выполненные тесты с `REGRESS.md`. Случаи «Проверить вручную» печатаются отдельно и остаются на человеке. Запускайте `check` только в доверенной подготовленной копии — он исполняет код тестов.

**Окружение, корень и эталон:**

- `match`, `conflicts`, `log`, `report` и `brief` работают в Go без Python; для `diff` нужен Git. Корень проекта выбирается в порядке `--root` → `SKILL_HARNESS_ROOT` → текущий каталог, относительные `--skills-dir`, `--regress` и `--journal` считаются от него (особые правила `--skills-dir` у `diff` — в [справочнике](docs/cli.md#diff)).
- Основной распространяемый инструмент — **Go CLI** (`bin/skill-harness`). **Python-эталон** в [tools/](tools/) повторяет те же восемь команды и служит для сверки реализаций и CI (`python tools/check.py` и `tests/compare_cli.py`); соответствие команд и отличие путей — в [справочнике](docs/cli.md#общие-правила-go-cli-и-отличие-python-эталона).
- Качество выбора скилла живым агентом не выводится из балла `match` (это сходство текста): оно проверяется вручную по случаям «выбор» и «контрпример». Подробнее — [чего не хватает статичному комплекту](docs/gaps.md) и [что контракт не решает](docs/contracts.md#что-контракт-не-решает).

**Журнал и данные.** Рабочий файл `runs/runs.jsonl` исключён из `.gitignore` этого проекта, но это правило не защищает другие репозитории. Для чтения примеров используйте [runs/runs.sample.jsonl](runs/runs.sample.jsonl) — `report` и `brief` журнал не изменяют. Не пишите в журнал секреты и исходные логи: фильтр `log` отсекает лишь часть шаблонов. При работе с внешней коллекцией сверяйте `git status` до и после и держите журнал вне обоих деревьев — раздел [Что попадёт в Git](docs/external-repository.md#что-попадёт-в-git).

**Разработка CLI и CI (отдельно от быстрого запуска).**

- В Linux и WSL используются цели [Makefile](Makefile): `make setup`, `make build`, `make check`, `make ci`. Полное описание целей и команды для Windows PowerShell без GNU Make — в [CONTRIBUTING, раздел 5](CONTRIBUTING.md#5-описание-команд-makefile) и [раздел 5 без Make](CONTRIBUTING.md#запуск-без-makefile).
- CI в [.github/workflows/ci.yml](.github/workflows/ci.yml) запускает Python-эталон на Python 3.12 и 3.13 (`make python-check`) и Go-проверки через `make ci-go` (vet, тесты, `check`, сравнение реализаций, масштаб и качество `match`). Перед PR — `make ci` и `git diff --check` ([CONTRIBUTING, раздел 12](CONTRIBUTING.md#12-git-workflow-и-подготовка-pull-request)).
- `make test-scale` (сценарии S01–S12 на 1/10/50/100 синтетических скиллах) проверяет структуру контрактов и поведение валидатора, а `make test-match-quality` — `match` на 100 синтетических контрактах и 1000 запросах RU/EN ([CONTRIBUTING, раздел 15](CONTRIBUTING.md#15-масштабные-проверки-и-бенчмарки)). Это не оценка точности на вашей рабочей коллекции.
- `make benchmark` измеряет время `validate --strict`, `conflicts`, `brief` и `report --json` без жёстких порогов времени и в обязательный CI не входит. Ручной отбор исполнителя и выбор моделей описаны в [chaos-and-routing](docs/chaos-and-routing.md) и [правилах разработки](CONTRIBUTING.md).

## Документация по ролям

**Пользователь скиллов**

- [Мои скиллы в отдельном Git-репозитории](docs/external-repository.md) — диагностика своей коллекции без её копирования и записи в неё.
- [Справочник команд](docs/cli.md) — все флаги по командам и таблица симптомов ошибок.
- [Контракт скилла](docs/contracts.md) и [ограничения автоматизации](docs/gaps.md) — обязательные поля и границы.

**Автор скиллов**

- [Один скилл от запроса до ревью](docs/workflow.md) — сквозной разбор на `example-check-image-tag`.
- Материалы `kit/`: [PROMPT](kit/PROMPT.md), [AUTHORING](kit/AUTHORING.md), [REGRESS](kit/REGRESS.md), [REVIEW](kit/REVIEW.md), [REVISE](kit/REVISE.md).
- [Защищённые поля и словарь инструментов](docs/contracts.md#защищённые-поля) — границы, которые нельзя ослаблять без человека.

**Разработчик CLI**

- [CONTRIBUTING.md](CONTRIBUTING.md) и [Makefile](Makefile) — архитектура, сборка, тесты и цели Make.
- [docs/contracts.md](docs/contracts.md) — контракт схемы, поиска `match` и сравнения `diff`.
- [Замысел проекта](docs/concept.md), [роутинг](docs/chaos-and-routing.md) и [лицензия MIT](LICENSE).

**Агент**

- [AGENTS.md](AGENTS.md) — роли, границы и стартовые проверки; [skill-harness-style](.agents/skills/skill-harness-style/SKILL.md) — обязательный стиль разработки и ревью.
- [Коды и диагностика CLI](docs/cli.md) — справка по фактическому выводу и кодам возврата.
- [Готовое read-only поручение](docs/external-repository.md#поручение-для-астры-или-другого-агента) — безопасная диагностика чужого дерева без `check` и записи.

**История и планы (отдельно от доступных возможностей)**

- [CHANGELOG.md](CHANGELOG.md) — подтверждённая история версий CLI, вошедших в `main` (у 0.5.2 нет тега и релиза).
- [ROADMAP.md](ROADMAP.md) — планы и backlog; пункты плана не являются уже реализованными возможностями.

## English summary

`skill-harness` is a local CLI (Go, version 0.5.2) for checking, matching and comparing agent skills. Build it with `go build -o bin/skill-harness .` and try `./bin/skill-harness match "проверь тег образа в рендере"`: `match` scores local front-matter text similarity and never runs the chosen skill.

To check skills in your own Git checkout without copying them into this repository, see [docs/external-repository.md](docs/external-repository.md) (guides are in Russian; CLI flags and JSON fields are language-independent).

For development acceptance run `./bin/skill-harness check` in a trusted copy with Python dependencies from `requirements.txt` installed (`make setup` and `make ci` on Linux and WSL); review the printed manual regression cases separately. No model API or cluster access is required, and the CLI never uploads queries or journals to external services. CLI releases and versions are tracked in [CHANGELOG.md](CHANGELOG.md), design plans in [ROADMAP.md](ROADMAP.md).
