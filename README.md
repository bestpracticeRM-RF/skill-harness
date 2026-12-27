# skill-harness

Набор правил, заготовок и инструментов, который превращает статичный комплект скиллов в замкнутый цикл: скиллы создаются и переписываются моделями, проверяются машиной, а результаты их применения возвращаются в систему.

Коротко о замысле: [docs/concept.md](docs/concept.md).

## Зачем

Обычный комплект скиллов — это методичка и шаблоны. Скилл пишут один раз руками, дальше он лежит без изменений, пока человек не заметит, что он устарел. У такого комплекта нет обратной связи: никто не знает, помог ли скилл, как часто его выбирали и где его пришлось править руками.

Здесь добавлен слой, который замыкает цикл:

| Шаг цикла | Что делает | Чем реализовано |
|---|---|---|
| Вариация | модель предлагает новый скилл или патч к существующему | `kit/PROMPT.md`, `kit/REVISE.md` |
| Отбор | машина проверяет контракт, ссылки и исполняемые проверки | `tools/validate_skills.py`, `tests/` |
| Закрепление | принятая версия получает номер и запись в журнале | поле `version`, `tools/log_run.py` |
| Данные | каждый прогон попадает в журнал, по нему считается пригодность | `runs/runs.jsonl`, `tools/runs_report.py` |

Чего именно не хватает статичному комплекту — в [docs/gaps.md](docs/gaps.md).

## Быстрый старт

Нужен Python 3.9 или новее.

```bash
python -m venv .venv
# Windows:
.\.venv\Scripts\activate
# Linux, macOS:
source .venv/bin/activate

pip install -r requirements.txt

python tools/validate_skills.py            # проверить скиллы и регрессионный набор
python -m unittest discover -s tests -v    # прогнать тесты
python tools/runs_report.py --journal runs/runs.sample.jsonl   # демонстрация сводки
```

Запись о прогоне:

```bash
python tools/log_run.py \
  --skill example-check-image-tag \
  --request "проверь тег образа у demo-api" \
  --exit-code 1 --verdict ok --reviewer "сильная модель"
```

## Состав

```text
docs/
  concept.md            что такое харнест и зачем нужна петля
  gaps.md               чего не хватает статичному комплекту скиллов
  contracts.md          схема контракта скилла и правила валидатора
  chaos-and-routing.md  коэффициент хаоса, роутинг, бюджет, проверка на согласованность
kit/
  AUTHORING.md          правила написания скиллов
  PROMPT.md             запрос на новый скилл
  REVISE.md             запрос на пересмотр скилла
  REGRESS.md            регрессионный набор, который только растёт
  ROUTING.md            таблица задач и классов моделей
skills/
  example-check-image-tag/   пример скилла с контрактом, скриптом и тестами
tools/
  validate_skills.py    валидатор контрактов, ссылок и проверок
  log_run.py            запись о прогоне в журнал
  runs_report.py        сводка по журналу
  runlog.py             схема журнала
tests/                  тесты скрипта, валидатора и инструментов
runs/                   журнал прогонов и демонстрационный образец
```

## Как пользоваться

1. Напиши скилл по `kit/PROMPT.md` или руками по `kit/AUTHORING.md`. Контракт обязателен — схема в `docs/contracts.md`.
2. Добавь три регрессионных случая в `kit/REGRESS.md`: успешный, отрицательный, «данных недостаточно».
3. Прогони валидатор и тесты. Ошибки валидатора — не замечания, а условие приёмки.
4. После каждого применения скилла записывай прогон через `tools/log_run.py`.
5. Раз в неделю смотри `tools/runs_report.py`. Скиллы с пометкой «деградирует» пересматривай через `kit/REVISE.md`.

## Что здесь намеренно нет

- привязки к конкретной компании, внутренним тикетам, путям и инструментам;
- реальных данных сред, секретов, токенов и персональных данных;
- оркестратора моделей: промпты рассчитаны на то, что их запускает человек или внешний агент.

## English summary

`skill-harness` is a small toolkit that turns a static set of agent skills into a closed loop: models draft and revise skills, a validator and tests accept or reject them, every run is appended to a journal, and a report turns that journal into a fitness signal. Everything is generic: no company data, no secrets, no machine-specific paths.
