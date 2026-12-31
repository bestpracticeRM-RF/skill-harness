// Command skill-harness validates skills and maintains a local run journal.
package main

import (
	"cmp"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
)

const usage = `skill-harness [--root DIR] КОМАНДА [параметры]

  validate   проверить контракты, ссылки и регрессионные случаи
  conflicts  найти общие и похожие триггеры, проверить поля выбора
  check      строгая проверка и запуск unittest из tests/
  diff       сравнить скиллы между двумя коммитами Git
  match      найти подходящие скиллы по текстовому запросу
  log        записать результат одного прогона
  report     показать статистику по версиям
  brief      собрать задание на пересмотр текущей версии

Справка по команде — skill-harness КОМАНДА --help`

type paths struct {
	root, skills, regress, journal string
}

func (p paths) resolve(name string) string {
	if filepath.IsAbs(name) {
		return filepath.Clean(name)
	}
	return filepath.Join(p.root, name)
}

func fail(err any) int {
	fmt.Fprintln(os.Stderr, "ERROR:", err)
	return 2
}

func main() { os.Exit(run(os.Args[1:])) }

func run(args []string) int {
	var p paths
	top := flag.NewFlagSet("skill-harness", flag.ContinueOnError)
	top.Usage = func() { fmt.Fprintln(top.Output(), usage) }
	top.StringVar(&p.root, "root", cmp.Or(os.Getenv("SKILL_HARNESS_ROOT"), "."), "корень проекта")
	version := top.Bool("version", false, "показать версию")
	if err := top.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return 0
		}
		return 2
	}
	if *version {
		fmt.Println("skill-harness 0.5.0")
		return 0
	}
	if top.NArg() == 0 {
		top.Usage()
		return 2
	}
	cmd := top.Arg(0)
	if cmd == "match" {
		root, err := filepath.Abs(p.root)
		if err != nil {
			return fail("неверный корень")
		}
		p.root = root
		return p.matchCommand(top.Args()[1:])
	}
	fs := flag.NewFlagSet("skill-harness "+cmd, flag.ContinueOnError)
	fs.StringVar(&p.root, "root", p.root, "корень проекта")
	fs.StringVar(&p.skills, "skills-dir", "skills", "каталог скиллов")
	if cmd == "validate" || cmd == "check" || cmd == "brief" {
		fs.StringVar(&p.regress, "regress", "kit/REGRESS.md", "таблица регрессий")
	}
	if cmd == "log" || cmd == "report" || cmd == "brief" {
		fs.StringVar(&p.journal, "journal", "runs/runs.jsonl", "журнал JSON Lines")
	}
	var skill, kind string
	if cmd == "log" || cmd == "brief" {
		fs.StringVar(&skill, "skill", "", "имя скилла")
	}
	if cmd == "log" || cmd == "report" {
		fs.StringVar(&kind, "run-kind", "real", "real, regression или consistency")
	}
	var diffBase, diffHead string
	var diffJSON bool
	if cmd == "diff" {
		fs.SetOutput(io.Discard)
		fs.Usage = func() {}
		fs.StringVar(&diffBase, "base", "", "обязательная база сравнения")
		fs.StringVar(&diffHead, "head", "HEAD", "конечная ревизия")
		fs.BoolVar(&diffJSON, "json", false, "вывести JSON")
	}
	var execute func() int
	switch cmd {
	case "diff":
		execute = func() int { return p.diff(diffBase, diffHead, diffJSON) }
	case "validate":
		strict := fs.Bool("strict", false, "считать предупреждения ошибками")
		skip := fs.Bool("no-regress", false, "пропустить таблицу регрессий")
		execute = func() int { _, code := p.validate(validationOptions{strict: *strict, skipRegress: *skip}); return code }
	case "conflicts":
		execute = func() int { _, code := p.validate(validationOptions{conflictsOnly: true}); return code }
	case "check":
		execute = func() int { return p.check() }
	case "log":
		fields := map[string]any{}
		fs.String("request", "", "краткий запрос без секретов")
		fs.String("verdict", "", "ok, rejected, needs-data или aborted")
		var versionFlag decimalInt64Flag
		fs.Var(&versionFlag, "version", "версия (по умолчанию из SKILL.md)")
		fs.String("branch", "", "ветка")
		fs.Int("exit-code", 0, "код возврата")
		fs.String("failure-class", "", "причина отклонения")
		fs.String("reviewer", "", "ревьюер")
		fs.Int("iterations", 1, "число попыток")
		fs.Bool("human-override", false, "решение изменил человек")
		fs.String("notes", "", "заметка без секретов")
		execute = func() int {
			fs.Visit(func(f *flag.Flag) {
				switch f.Name {
				case "root", "skills-dir", "journal", "run-kind", "skill":
					return
				}
				key := strings.ReplaceAll(f.Name, "-", "_")
				fields[key] = f.Value.(flag.Getter).Get()
			})
			return p.logRun(skill, kind, fields)
		}
	case "report":
		window := fs.Int("window", 5, "размер окна оценок")
		threshold := fs.Float64("threshold", 0.6, "порог доли успеха от 0 до 1")
		jsonOutput := fs.Bool("json", false, "вывести JSON")
		execute = func() int { return p.report(kind, *window, *threshold, *jsonOutput) }
	case "brief":
		execute = func() int { return p.brief(skill) }
	default:
		top.Usage()
		return 2
	}
	if err := fs.Parse(top.Args()[1:]); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			if cmd == "diff" {
				fmt.Fprint(os.Stdout, diffUsage)
			}
			return 0
		}
		if cmd == "diff" {
			return fail("неверные аргументы")
		}
		return 2
	}
	if fs.NArg() != 0 {
		return fail("лишние аргументы")
	}
	if (cmd == "log" || cmd == "report") && !slices.Contains(runKinds, kind) {
		return fail("неизвестный тип прогона")
	}
	root, err := filepath.Abs(p.root)
	if err != nil {
		return fail(err)
	}
	p.root = root
	if cmd != "diff" {
		p.skills = p.resolve(p.skills)
	}
	if p.regress != "" {
		p.regress = p.resolve(p.regress)
	}
	if p.journal != "" {
		p.journal = p.resolve(p.journal)
	}
	return execute()
}
