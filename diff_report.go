package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"strconv"
	"strings"
)

func escapeDiffText(value string) string {
	var builder strings.Builder
	for _, char := range value {
		if char < 0x20 || char == 0x7F || (char >= 0x80 && char <= 0x9F) {
			fmt.Fprintf(&builder, "\\u%04x", char)
		} else {
			builder.WriteRune(char)
		}
	}
	return builder.String()
}

func escapeJSONControls(text string) string {
	var builder strings.Builder
	for _, char := range text {
		if char == 0x7F || (char >= 0x80 && char <= 0x9F) {
			fmt.Fprintf(&builder, "\\u%04x", char)
		} else {
			builder.WriteRune(char)
		}
	}
	return builder.String()
}

func diffVersionText(version *int64) string {
	if version == nil {
		return "—"
	}
	return strconv.FormatInt(*version, 10)
}

func diffListText(items []string) string {
	if len(items) == 0 {
		return "нет"
	}
	escaped := make([]string, 0, len(items))
	for _, item := range items {
		escaped = append(escaped, escapeDiffText(item))
	}
	return strings.Join(escaped, ", ")
}

func yesNo(value bool) string {
	if value {
		return "да"
	}
	return "нет"
}

func renderDiffText(report *diffReport, skillsDir string) string {
	summary := report.Summary
	lines := []string{
		fmt.Sprintf("Сравнение %s: %s..%s", escapeDiffText(displayDiffText(skillsDir)), report.Base, report.Head),
		fmt.Sprintf("Скиллов: добавлено %d, удалено %d, изменено %d, некорректно %d; ошибок: %d, на ревью: %d",
			summary.Added, summary.Removed, summary.Modified, summary.Invalid, summary.Errors, summary.Reviews),
	}
	marks := map[string]string{"added": "+", "removed": "-", "modified": "~", "invalid": "!"}
	for _, skill := range report.Skills {
		lines = append(lines, fmt.Sprintf("%s %s: v%s -> v%s | поля: %s | тело: %s | режим: %s | файлы: %s",
			marks[skill.Status],
			escapeDiffText(skill.Name),
			diffVersionText(skill.BaseVersion),
			diffVersionText(skill.HeadVersion),
			diffListText(skill.ChangedFields),
			yesNo(skill.BodyChanged),
			yesNo(skill.ModeChanged),
			diffListText(skill.ChangedFiles),
		))
		for _, item := range skill.Findings {
			parts := []string{item.Level + " " + item.Code}
			if item.Field != nil {
				parts = append(parts, "поле="+escapeDiffText(*item.Field))
			}
			if item.Side != nil {
				parts = append(parts, "сторона="+escapeDiffText(*item.Side))
			}
			parts = append(parts, fmt.Sprintf("количество=%d", item.Count))
			lines = append(lines, "  "+strings.Join(parts, " "))
		}
	}
	return strings.Join(lines, "\n") + "\n"
}

func encodeDiffJSON(report *diffReport) error {
	var buffer bytes.Buffer
	encoder := json.NewEncoder(&buffer)
	encoder.SetIndent("", "  ")
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(report); err != nil {
		return err
	}
	_, err := os.Stdout.WriteString(escapeJSONControls(buffer.String()))
	return err
}
