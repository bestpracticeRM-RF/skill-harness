package main

import (
	"fmt"
	"maps"
	"os"
	"regexp"
	"slices"
	"strings"
	"time"
)

const legacyHeader = "| ID | Скилл | Запрос | Ожидание | Источник | Дата | Статус |"
const regressHeader = legacyHeader + " Вид | Тест |"

var (
	caseID    = regexp.MustCompile(`^R-\d{3,}$`)
	testID    = regexp.MustCompile(`^test_[\pL\pN_]+\.[\pL\pN_]+\.test_[\pL\pN_]+$`)
	caseKinds = []string{"выбор", "контрпример", "нет данных", "отказ", "успех"}
)

type testCase struct{ id, skill, kind, test string }

func (p *problems) regressions(path string, skills map[string]bool) []testCase {
	if !regular(path) {
		p.err(path, "файл не найден")
		return nil
	}
	text, err := readText(path)
	if err != nil {
		p.err(path, "%v", err)
		return nil
	}
	columns := 0
	seen := map[string]int{}
	kinds := map[string]map[string]bool{}
	var cases []testCase
	for i, line := range strings.Split(text, "\n") {
		row := strings.TrimSpace(line)
		if !strings.HasPrefix(row, "|") || strings.Trim(row, "|- ") == "" {
			continue
		}
		switch row {
		case regressHeader:
			columns = 9
			continue
		case legacyHeader:
			columns = 7
			p.warn(path, "устаревшая таблица, добавь колонки Вид и Тест")
			continue
		}
		problem := func(format string, args ...any) {
			p.err(path, "строка %d: %s", i+1, fmt.Sprintf(format, args...))
		}
		if columns == 0 {
			problem("нет заголовка таблицы перед случаем")
			continue
		}
		cells := strings.Split(strings.TrimSuffix(row[1:], "|"), "|")
		if len(cells) != columns {
			problem("ожидается %d колонок", columns)
			continue
		}
		for j := range cells {
			cells[j] = strings.TrimSpace(cells[j])
		}
		c := testCase{id: cells[0], skill: cells[1], kind: "вид не указан", test: "вручную"}
		if !caseID.MatchString(c.id) {
			problem("идентификатор не подходит под шаблон R-000")
			continue
		}
		if n, ok := seen[c.id]; ok {
			problem("идентификатор %s уже есть в строке %d", c.id, n)
		}
		seen[c.id] = i + 1
		if date, err := time.Parse(time.DateOnly, cells[5]); err != nil || date.Year() < 1 {
			problem("нужна календарная дата ГГГГ-ММ-ДД")
		}
		if cells[2] == "" || cells[3] == "" || cells[4] == "" {
			problem("запрос, ожидание и источник не могут быть пустыми")
		}
		if cells[6] == "отменён" {
			continue
		}
		if cells[6] != "активен" {
			problem("статус должен быть «активен» или «отменён»")
			continue
		}
		if !skills[c.skill] {
			problem("скилла «%s» нет в каталоге скиллов", c.skill)
		}
		if columns == 9 {
			c.kind, c.test = cells[7], cells[8]
			if !slices.Contains(caseKinds, c.kind) {
				problem("неизвестный вид случая")
			}
			if c.test != "вручную" && !testID.MatchString(c.test) {
				problem("нужен ID теста unittest или «вручную»")
			}
			if kinds[c.skill] == nil {
				kinds[c.skill] = map[string]bool{}
			}
			kinds[c.skill][c.kind] = true
		}
		cases = append(cases, c)
	}
	for _, name := range slices.Sorted(maps.Keys(kinds)) {
		var missing []string
		for _, kind := range caseKinds {
			if !kinds[name][kind] {
				missing = append(missing, kind)
			}
		}
		if len(missing) > 0 {
			p.err(path, "%s: нет активных случаев — %s", name, strings.Join(missing, ", "))
		}
	}
	if columns == 0 {
		p.err(path, "нет строки заголовка таблицы в точном виде")
	}
	return cases
}

func (p paths) brief(skill string) int {
	file, err := p.skillFile(skill)
	if err != nil {
		return fail(err)
	}
	v, err := readVersion(file)
	if err != nil {
		return fail(err)
	}
	names, err := p.skillNames(true)
	if err != nil {
		return fail(err)
	}
	issues := problems{root: p.root}
	cases := issues.regressions(p.regress, names)
	if issues.errors > 0 {
		fmt.Fprintln(os.Stderr, "ERROR: проверь таблицу случаев через skill-harness validate --strict")
		return 1
	}
	rows, invalid, err := readJournal(p.journal)
	if err != nil {
		return fail(err)
	}
	if len(invalid) > 0 {
		fmt.Fprintf(os.Stderr, "ERROR: строка журнала %d недействительна\n", invalid[0].Line)
		return 1
	}
	var selected []record
	outcomes := map[string]int{}
	for _, r := range rows {
		if r.Skill == skill && r.Version == v && r.RunKind == "real" {
			selected = append(selected, r)
			outcomes[r.Verdict]++
		}
	}
	fmt.Printf("# Пересмотр %s v%d\n", skill, v)
	fmt.Printf("Открой skills/%s/SKILL.md и kit/REVISE.md.\n", skill)
	fmt.Printf("Рабочих прогонов этой версии — %d.\n", len(selected))
	for _, key := range slices.Sorted(maps.Keys(outcomes)) {
		fmt.Printf("- %s x %d\n", key, outcomes[key])
	}
	for _, r := range selected {
		if r.Verdict == "rejected" {
			fmt.Printf("- Строка %d, причина %s, попыток %d.\n", r.line, *r.FailureClass, r.Iterations)
		}
	}
	fmt.Println("## Активные случаи в таблице регрессий")
	for _, c := range cases {
		if c.skill == skill {
			fmt.Printf("- %s (%s, %s)\n", c.id, c.kind, c.test)
		}
	}
	if outcomes["rejected"] == 0 {
		fmt.Println("Отклонений нет. Данных для изменения инструкции недостаточно.")
	} else {
		fmt.Println("Сверь замечания с результатами ревью. Отдели дефект инструкции от ошибок исполнения.")
		fmt.Println("Для подтверждённого дефекта предложи минимальный патч и тест, который воспроизводит сбой.")
	}
	return 0
}
