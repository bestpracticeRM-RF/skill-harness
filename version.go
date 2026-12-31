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

func (flag *decimalInt64Flag) Set(raw string) error {
	value, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64)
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
