package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

type matchQualityQuery struct {
	ID    string `json:"id"`
	Query string `json:"query"`
}

type matchQualityRow struct {
	ID     string      `json:"id"`
	Result matchResult `json:"result"`
}

// TestMatchQualityBatch is compiled into a temporary test binary by
// tests/match_quality.py. Normal go test runs skip it without environment.
func TestMatchQualityBatch(t *testing.T) {
	root := os.Getenv("MATCH_QUALITY_ROOT")
	input := os.Getenv("MATCH_QUALITY_INPUT")
	output := os.Getenv("MATCH_QUALITY_OUTPUT")
	if root == "" || input == "" || output == "" {
		t.Skip("MATCH_QUALITY_ROOT/INPUT/OUTPUT не заданы")
	}
	skills, err := loadMatchSkills(filepath.Join(root, "skills"))
	if err != nil {
		t.Fatalf("загрузка коллекции: %v", err)
	}
	raw, err := os.ReadFile(input)
	if err != nil {
		t.Fatalf("чтение запросов: %v", err)
	}
	var queries []matchQualityQuery
	if err := json.Unmarshal(raw, &queries); err != nil {
		t.Fatalf("разбор запросов: %v", err)
	}
	rows := make([]matchQualityRow, 0, len(queries))
	for _, query := range queries {
		rows = append(rows, matchQualityRow{
			ID:     query.ID,
			Result: matchSkills(skills, query.Query, 3),
		})
	}
	encoded, err := json.Marshal(rows)
	if err != nil {
		t.Fatalf("сериализация результатов: %v", err)
	}
	if err := os.WriteFile(output, encoded, 0o600); err != nil {
		t.Fatalf("запись результатов: %v", err)
	}
}
