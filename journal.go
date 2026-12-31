package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

var (
	runKinds = []string{"real", "regression", "consistency"}
	verdicts = []string{"ok", "rejected", "needs-data", "aborted"}
	causes   = []string{"skill", "selection", "executor", "spec", "environment", "reviewer", "human", "unknown"}
	fields   = []string{"ts", "skill", "version", "request", "branch", "exit_code", "verdict", "reviewer", "iterations", "human_override", "notes", "run_kind", "failure_class"}
	limits   = map[string]int{"skill": 64, "request": 300, "branch": 100, "reviewer": 100, "notes": 500}
)

type record struct {
	TS            string  `json:"ts"`
	Skill         string  `json:"skill"`
	Version       int64   `json:"version"`
	Request       string  `json:"request"`
	Branch        *string `json:"branch"`
	ExitCode      *int    `json:"exit_code"`
	Verdict       string  `json:"verdict"`
	Reviewer      *string `json:"reviewer"`
	Iterations    int     `json:"iterations"`
	HumanOverride bool    `json:"human_override"`
	Notes         *string `json:"notes"`
	RunKind       string  `json:"run_kind"`
	FailureClass  *string `json:"failure_class"`
	line          int
	when          time.Time
}

type issue struct {
	Line  int    `json:"line"`
	Error string `json:"error"`
}

func checkText(key string, v any, required bool) (*string, error) {
	if v == nil {
		if required {
			return nil, fmt.Errorf("поле %s обязательно", key)
		}
		return nil, nil
	}
	s, ok := v.(string)
	s = strings.TrimSpace(s)
	if !ok || s == "" || !utf8.ValidString(s) {
		return nil, fmt.Errorf("поле %s: нужна непустая строка", key)
	}
	if n := limits[key]; utf8.RuneCountInString(s) > n {
		return nil, fmt.Errorf("поле %s: длиннее %d символов", key, n)
	}
	if sensitive(s) {
		return nil, fmt.Errorf("поле %s: похоже на секрет или персональные данные, запись отклонена. Переформулируй без значений и адресов", key)
	}
	return &s, nil
}

func timestamp(raw any) (time.Time, error) {
	text, _ := raw.(string)
	text = strings.TrimSpace(text)
	if text == "" {
		return time.Time{}, errors.New("поле ts обязательно")
	}
	text = strings.Replace(text, " ", "T", 1)
	for _, layout := range []string{time.RFC3339, "2006-01-02T15:04Z07:00", "2006-01-02T15:04:05Z0700", "2006-01-02T15:04Z0700"} {
		if t, err := time.Parse(layout, text); err == nil && t.Year() > 0 {
			_, offset := t.Zone()
			if offset > -86400 && offset < 86400 {
				return t, nil
			}
		}
	}
	for _, layout := range []string{time.DateOnly, "2006-01-02T15:04:05", "2006-01-02T15:04"} {
		if _, err := time.Parse(layout, text); err == nil {
			return time.Time{}, errors.New("поле ts: нужен часовой пояс")
		}
	}
	return time.Time{}, errors.New("поле ts: нужен формат ISO 8601, например 2026-12-27T10:15:00+03:00")
}

func validateRecord(data map[string]any) (record, error) {
	var r record
	for key := range data {
		if !slices.Contains(fields, key) {
			return r, errors.New("неизвестные поля записи")
		}
	}
	t, err := timestamp(data["ts"])
	if err != nil {
		return r, err
	}
	r.when = t
	r.TS = t.Format("2006-01-02T15:04:05.999999-07:00")
	skill, err := checkText("skill", data["skill"], true)
	if err != nil {
		return r, err
	}
	r.Skill = *skill
	if !validName(r.Skill) {
		return r, errors.New("поле skill: требуется имя скилла без пути")
	}
	version, ok := versionValue(data["version"])
	if !ok {
		return r, errors.New("поле version: нужно целое число не меньше 1")
	}
	r.Version = version
	req, err := checkText("request", data["request"], true)
	if err != nil {
		return r, err
	}
	r.Request = *req
	r.Branch, err = checkText("branch", data["branch"], false)
	if err != nil {
		return r, err
	}
	if data["exit_code"] != nil {
		code, ok := data["exit_code"].(int)
		if !ok {
			return r, errors.New("поле exit_code: нужно целое число или null")
		}
		r.ExitCode = &code
	}
	r.Verdict, _ = data["verdict"].(string)
	if !slices.Contains(verdicts, r.Verdict) {
		return r, fmt.Errorf("поле verdict: допустимы %s", strings.Join(verdicts, ", "))
	}
	r.RunKind = "real"
	if v, ok := data["run_kind"]; ok {
		r.RunKind, _ = v.(string)
		if !slices.Contains(runKinds, r.RunKind) {
			return r, errors.New("неизвестный тип прогона")
		}
	}
	if data["failure_class"] != nil {
		cause, _ := data["failure_class"].(string)
		if r.Verdict != "rejected" || !slices.Contains(causes, cause) {
			return r, errors.New("failure_class допустим только для rejected и должен быть известным кодом")
		}
		r.FailureClass = &cause
	} else if r.Verdict == "rejected" {
		unknown := "unknown"
		r.FailureClass = &unknown
	}
	r.Reviewer, err = checkText("reviewer", data["reviewer"], false)
	if err != nil {
		return r, err
	}
	r.Iterations = 1
	if value, ok := data["iterations"]; ok {
		r.Iterations, _ = value.(int)
		if r.Iterations < 1 {
			return r, errors.New("поле iterations: нужно целое число не меньше 1")
		}
	}
	if value, ok := data["human_override"]; ok {
		v, ok := value.(bool)
		if !ok {
			return r, errors.New("поле human_override: нужно true или false")
		}
		r.HumanOverride = v
	}
	r.Notes, err = checkText("notes", data["notes"], false)
	return r, err
}

// A row is flat. Read keys before decoding values so repeated keys cannot silently win.
func parseRow(line []byte) (record, error) {
	var zero record
	invalid := errors.New("неверный JSON")
	if !json.Valid(line) {
		return zero, invalid
	}
	dec := json.NewDecoder(bytes.NewReader(line))
	dec.UseNumber()
	start, err := dec.Token()
	if err != nil || start != json.Delim('{') {
		return zero, errors.New("запись должна быть объектом JSON")
	}
	row := map[string]any{}
	for dec.More() {
		key, err := dec.Token()
		if err != nil {
			return zero, invalid
		}
		name := key.(string)
		if _, ok := row[name]; ok {
			return zero, errors.New("повтор поля JSON")
		}
		var value any
		if err := dec.Decode(&value); err != nil {
			return zero, invalid
		}
		if number, ok := value.(json.Number); ok {
			if name == "version" {
				if i, err := strconv.ParseInt(number.String(), 10, 64); err == nil {
					value = i
				}
			} else if i, err := strconv.Atoi(number.String()); err == nil {
				value = i
			}
		}
		row[name] = value
	}
	return validateRecord(row)
}

func readJournal(path string) ([]record, []issue, error) {
	issues := []issue{}
	var rows []record
	file, err := os.Open(path)
	if errors.Is(err, os.ErrNotExist) {
		return rows, issues, nil
	}
	if err != nil {
		return nil, nil, err
	}
	defer file.Close()
	reader := bufio.NewReader(file)
	for n := 1; ; n++ {
		raw, err := reader.ReadBytes('\n')
		if err != nil && err != io.EOF {
			return nil, nil, err
		}
		if !utf8.Valid(raw) {
			return nil, nil, errors.New("журнал не в UTF-8")
		}
		if len(bytes.TrimSpace(raw)) != 0 {
			row, problem := parseRow(raw)
			if problem != nil {
				issues = append(issues, issue{n, problem.Error()})
			} else {
				row.line = n
				rows = append(rows, row)
			}
		}
		if err == io.EOF {
			break
		}
	}
	return rows, issues, nil
}

func appendRecord(path string, r record) (err error) {
	data, err := json.Marshal(r)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		return err
	}
	f, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_RDWR, 0600)
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, f.Close()) }()
	st, err := f.Stat()
	if err != nil {
		return err
	}
	if st.Size() > 0 {
		var last [1]byte
		if _, err = f.ReadAt(last[:], st.Size()-1); err != nil {
			return err
		}
		if last[0] != '\n' {
			data = append([]byte{'\n'}, data...)
		}
	}
	_, err = f.Write(append(data, '\n'))
	return err
}

func (p paths) logRun(name, kind string, data map[string]any) int {
	file, err := p.skillFile(name)
	if err != nil {
		fmt.Println("ERROR:", err)
		return 2
	}
	if _, ok := data["version"]; !ok {
		version, err := readVersion(file)
		if err != nil {
			return fail(err)
		}
		data["version"] = version
	}
	data["ts"] = time.Now().Format("2006-01-02T15:04:05-07:00")
	data["skill"] = name
	data["run_kind"] = kind
	r, err := validateRecord(data)
	if err == nil {
		err = appendRecord(p.journal, r)
	}
	if err != nil {
		fmt.Println("ERROR: запись отклонена:", err)
		return 2
	}
	fmt.Println("Запись добавлена:", p.journal)
	return 0
}
