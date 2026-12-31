package main

import (
	"strconv"
	"strings"
)

const maxSkillVersion int64 = 9223372036854775807

type decimalInt64Flag struct {
	value int64
}

func (flag *decimalInt64Flag) String() string {
	if flag == nil {
		return "0"
	}
	return strconv.FormatInt(flag.value, 10)
}

func parseDecimalInt64(raw string) (int64, error) {
	text := strings.TrimSpace(raw)
	if text == "" {
		return 0, strconv.ErrSyntax
	}
	index := 0
	if text[0] == '+' || text[0] == '-' {
		index = 1
	}
	if index >= len(text) {
		return 0, strconv.ErrSyntax
	}
	body := text[index:]
	for position := 0; position < len(body); position++ {
		char := body[position]
		if char >= '0' && char <= '9' {
			continue
		}
		if char == '_' && position > 0 && position+1 < len(body) &&
			body[position-1] >= '0' && body[position-1] <= '9' &&
			body[position+1] >= '0' && body[position+1] <= '9' {
			continue
		}
		return 0, strconv.ErrSyntax
	}
	cleaned := text[:index] + strings.ReplaceAll(body, "_", "")
	return strconv.ParseInt(cleaned, 10, 64)
}

func (flag *decimalInt64Flag) Set(raw string) error {
	value, err := parseDecimalInt64(raw)
	if err != nil {
		return err
	}
	flag.value = value
	return nil
}

func (flag *decimalInt64Flag) Get() any {
	return flag.value
}

func versionValue(value any) (int64, bool) {
	switch number := value.(type) {
	case int64:
		return number, number >= 1 && number <= maxSkillVersion
	case int:
		converted := int64(number)
		return converted, converted >= 1 && converted <= maxSkillVersion
	default:
		return 0, false
	}
}
