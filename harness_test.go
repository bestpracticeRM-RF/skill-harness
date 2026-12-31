package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func TestSensitive(t *testing.T) {
	for _, text := range []string{"token=FAKE_MARKER для примера", "пароль=пример на стенде", "пароль: абв для теста", "token=ok", "secret: abc", "user@example.invalid", `{"token":"demo"}`} {
		if !sensitive(text) {
			t.Errorf("accepted %q", text)
		}
	}
	for _, text := range []string{"проверь секрет: есть ли утечка", "secret: check in render", "проверь токен доступа", "проверь тег у Secret-манифеста"} {
		if sensitive(text) {
			t.Errorf("rejected %q", text)
		}
	}
}

func TestJournal(t *testing.T) {
	journal := filepath.Join(t.TempDir(), "runs", "log.jsonl")
	raw := `{"ts":"2026-01-02T10:15:00Z","skill":"demo","version":2,"request":"test","verdict":"rejected"}`
	row, err := parseRow([]byte(raw))
	if err != nil {
		t.Fatal(err)
	}
	if row.RunKind != "real" || row.FailureClass == nil || *row.FailureClass != "unknown" || row.Iterations != 1 {
		t.Fatalf("defaults: %+v", row)
	}
	if err := appendRecord(journal, row); err != nil {
		t.Fatal(err)
	}
	st, err := os.Stat(journal)
	if err != nil {
		t.Fatal(err)
	}
	if runtime.GOOS != "windows" && st.Mode().Perm()&0077 != 0 {
		t.Errorf("permissions: %v", st.Mode())
	}
	rows, issues, err := readJournal(journal)
	if err != nil || len(issues) > 0 || len(rows) != 1 || rows[0].line != 1 {
		t.Fatalf("read: %v %v %v", rows, issues, err)
	}
	for _, field := range []string{`"version":3`, `"PRIVATE":false`, `"run_kind":null`, `"iterations":true`, `"human_override":0`, `"notes":"token=FAKE_MARKER пояснение"`} {
		_, err := parseRow([]byte(strings.TrimSuffix(raw, "}") + "," + field + "}"))
		if err == nil || strings.Contains(err.Error(), "PRIVATE") || strings.Contains(err.Error(), "FAKE_MARKER") {
			t.Errorf("invalid row: %v", err)
		}
	}
}

func TestReportOrderAndWindow(t *testing.T) {
	var rows []record
	for _, data := range [][2]string{{"2026-01-01T22:00:00Z", "rejected"}, {"2026-01-02T00:00:00+03:00", "ok"}, {"2026-01-02T01:00:00Z", "aborted"}} {
		row, err := validateRecord(map[string]any{"ts": data[0], "verdict": data[1], "skill": "demo", "version": 1, "request": "test"})
		if err != nil {
			t.Fatal(err)
		}
		rows = append(rows, row)
	}
	s := summarize(rows, 1, 0.6)
	if !s.Degrading || s.Last != "2026-01-02" || s.Evaluated != 2 || *s.FirstTryRate != 0.5 || *s.RecentOKRate != 0 {
		t.Fatalf("report: %+v", s)
	}
	if *fraction(1, 16) != 0.062 || fraction(0, 0) != nil {
		t.Fatal("unexpected rounding")
	}
}

func TestLocalTarget(t *testing.T) {
	root := t.TempDir()
	for _, target := range []string{"../outside", "/etc/passwd", "C:/file", `..\outside`} {
		if _, ok := localTarget(root, target); ok {
			t.Errorf("accepted %q", target)
		}
	}
	if _, ok := localTarget(root, "scripts/test.py"); !ok {
		t.Error("expected a local path")
	}
}

func TestConflictsWithoutPython(t *testing.T) {
	t.Setenv("PYTHON", filepath.Join(t.TempDir(), "missing"))
	if code := run([]string{"conflicts"}); code != 0 {
		t.Fatalf("conflicts: %d", code)
	}
}

func TestCommandsWithoutPython(t *testing.T) {
	t.Setenv("PYTHON", filepath.Join(t.TempDir(), "missing"))
	journal := filepath.Join(t.TempDir(), "journal.jsonl")
	for _, args := range [][]string{
		{"log", "--skill", "example-check-image-tag", "--request", "проверка", "--verdict", "ok"},
		{"report", "--json"},
		{"brief", "--skill", "example-check-image-tag"},
	} {
		if code := run(append(args, "--journal", journal)); code != 0 {
			t.Fatalf("%v: %d", args, code)
		}
	}
	data, err := os.ReadFile(journal)
	if err != nil || !json.Valid(data) {
		t.Fatalf("journal: %v", err)
	}
}
