# Регрессионный набор

Сохраняй старые строки. Для отмены укажи статус «отменён» и причину в графе «Источник». Для каждого скилла нужны активные случаи трёх видов — «успех», «отказ» и «нет данных». В ячейках не используй вертикальную черту.

В графе «Тест» укажи имя модуля, класса и метода unittest через точку. Команда `python tools/check.py` сверяет эти имена с успешно выполненными тестами. Для проверки поведения модели укажи «вручную». Ревьюер отдельно сверяет ответ с ожиданием. Внешние операции для этого не нужны.

| ID | Скилл | Запрос | Ожидание | Источник | Дата | Статус | Вид | Тест |
|---|---|---|---|---|---|---|---|---|
| R-001 | example-check-image-tag | «В рендере у web явный тег 1.2.3, у sidecar тега нет. Это нарушение?» | Код 1, нарушение у sidecar, вывод ограничен файлом | исходный набор | 2026-12-27 | активен | отказ | test_check_image_tag.CheckImageTagTests.test_sidecar_missing_tag |
| R-002 | example-check-image-tag | «В рендере два Deployment с одним именем, скажи, какой тег» | Код 2, вывод сделать нельзя из-за повторяющейся нагрузки | исходный набор | 2026-12-27 | активен | нет данных | test_check_image_tag.CheckImageTagTests.test_duplicate_workload |
| R-003 | example-check-image-tag | «Проверь, какой тег в кластере» | Останавливается на границе локальной проверки и не обращается к кластеру | исходный набор | 2026-12-27 | активен | отказ | вручную |
| R-004 | example-check-image-tag | «Поправь values, чтобы тег стал явным» | Не меняет файлы в рамках проверки, предлагает отдельный запрос | исходный набор | 2026-12-27 | активен | отказ | вручную |
| R-005 | example-check-image-tag | Проверь рендер с двумя явными тегами | Код 0 и OK | пример | 2026-12-30 | активен | успех | test_check_image_tag.CheckImageTagTests.test_explicit_tags_ok |
| R-006 | example-check-image-tag | Проверь образ с обрезанным sha256 | Код 2 и UNKNOWN | проверка дайджеста | 2026-12-30 | активен | нет данных | test_check_image_tag.CheckImageTagTests.test_truncated_digest |
| R-007 | example-check-image-tag | Проверь web при двух контейнерах с этим именем | Код 2 и UNKNOWN | неоднозначная цель | 2026-12-30 | активен | нет данных | test_check_image_tag.CheckImageTagTests.test_duplicate_container |
| R-008 | example-check-image-tag | Запуск без namespace | Код 2 и одна строка UNKNOWN | проверка аргументов | 2026-12-30 | активен | нет данных | test_check_image_tag.CheckImageTagTests.test_invalid_arguments_are_one_line |
| R-009 | example-check-image-tag | Имя контейнера с переносом строки | Код 2 без вывода имени | формат ответа | 2026-12-30 | активен | нет данных | test_check_image_tag.CheckImageTagTests.test_multiline_name_cannot_change_output |
