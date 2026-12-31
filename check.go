package main

import (
	_ "embed"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

//go:embed tools/runner.py
var runner string

func python() (string, error) {
	candidates := []string{"python3", "python"}
	if value := os.Getenv("PYTHON"); value != "" {
		candidates = []string{value}
	}
	for _, name := range candidates {
		if path, err := exec.LookPath(name); err == nil {
			return filepath.Abs(path)
		}
	}
	return "", fmt.Errorf("не найден Python 3, проверь PYTHON и PATH")
}

func (p *problems) checkSyntax(path string) {
	exe, err := python()
	if err != nil {
		p.warn(path, "пропущена проверка синтаксиса: %v", err)
		return
	}
	// Parse only. Never import or execute the file listed in checks.
	const script = `import ast, pathlib, sys
ast.parse(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))`
	if err := exec.Command(exe, "-I", "-B", "-c", script, path).Run(); err != nil {
		p.err(path, "скрипт не разбирается: %v", err)
	}
}

func (p paths) check() int {
	cases, code := p.validate(validationOptions{strict: true})
	if code != 0 {
		return code
	}
	tests := filepath.Join(p.root, "tests")
	if info, err := os.Stat(tests); err != nil || !info.IsDir() {
		return fail("нет каталога tests")
	}
	exe, err := python()
	if err != nil {
		return fail(err)
	}
	tmp, err := os.MkdirTemp("", "skill-harness-")
	if err != nil {
		return fail(err)
	}
	defer os.RemoveAll(tmp)
	report := filepath.Join(tmp, "result.json")
	cmd := exec.Command(exe, "-B", "-c", runner, tests, report)
	binary, err := os.Executable()
	if err != nil {
		return fail(err)
	}
	cmd.Dir = p.root
	cmd.Env = append(cmd.Environ(), "SKILL_HARNESS_TEST_BIN="+binary, "PYTHON="+exe, "PYTHONIOENCODING=utf-8")
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if err := cmd.Run(); err != nil {
		return fail(fmt.Errorf("сбой запуска тестов: %w", err))
	}
	data, err := os.ReadFile(report)
	if err != nil {
		return fail("нет отчёта unittest")
	}
	var result struct {
		OK     bool     `json:"ok"`
		Passed []string `json:"passed"`
	}
	if json.Unmarshal(data, &result) != nil || result.Passed == nil {
		return fail("неверный отчёт unittest")
	}
	passed := map[string]bool{}
	for _, id := range result.Passed {
		passed[id] = true
	}
	var manual []string
	for _, c := range cases {
		if c.test == "вручную" {
			manual = append(manual, c.id)
		} else if !passed[c.test] {
			fmt.Printf("ERROR %s: нет успешно выполненного теста %s\n", c.id, c.test)
			result.OK = false
		}
	}
	if len(manual) > 0 {
		fmt.Println("Проверить вручную — " + strings.Join(manual, ", "))
	}
	if !result.OK {
		return 1
	}
	return 0
}
