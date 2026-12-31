package main

import (
	"errors"
	"math/big"
	"strconv"
	"strings"
	"unicode"
)

const maxSkillVersion int64 = 9223372036854775807
const versionRangeErrorText = "поле version: нужно целое число от 1 до 9223372036854775807"

var (
	errVersionSyntax = errors.New("нужна десятичная запись целого числа")
	errVersionRange  = errors.New(versionRangeErrorText)
)

type decimalInt64Flag struct {
	value int64
}

func (flag *decimalInt64Flag) String() string {
	if flag == nil {
		return "0"
	}
	return strconv.FormatInt(flag.value, 10)
}

// unicodeDecimalDigit returns the decimal value of a Unicode Nd digit using
// the standard Unicode tables shipped with Go.
func unicodeDecimalDigit(value rune) (int, bool) {
	if value >= '0' && value <= '9' {
		return int(value - '0'), true
	}
	for _, item := range unicode.Nd.R16 {
		if value < rune(item.Lo) {
			break
		}
		if value <= rune(item.Hi) {
			offset := int(value - rune(item.Lo))
			if item.Stride > 1 {
				offset /= int(item.Stride)
			}
			return offset % 10, true
		}
	}
	for _, item := range unicode.Nd.R32 {
		if value < rune(item.Lo) {
			break
		}
		if value <= rune(item.Hi) {
			offset := int(value - rune(item.Lo))
			if item.Stride > 1 {
				offset /= int(item.Stride)
			}
			return offset % 10, true
		}
	}
	return 0, false
}

func parseDecimalInt64(raw string) (int64, error) {
	runes := []rune(strings.TrimSpace(raw))
	if len(runes) == 0 {
		return 0, errVersionSyntax
	}
	sign := big.NewInt(1)
	position := 0
	if runes[0] == '+' || runes[0] == '-' {
		if runes[0] == '-' {
			sign = big.NewInt(-1)
		}
		position = 1
	}
	if position >= len(runes) {
		return 0, errVersionSyntax
	}
	value := big.NewInt(0)
	ten := big.NewInt(10)
	previousDigit := false
	digitCount := 0
	for position < len(runes) {
		char := runes[position]
		if digit, ok := unicodeDecimalDigit(char); ok {
			value.Mul(value, ten)
			value.Add(value, big.NewInt(int64(digit)))
			previousDigit = true
			digitCount++
			position++
			continue
		}
		if char == '_' && previousDigit && position+1 < len(runes) {
			if _, ok := unicodeDecimalDigit(runes[position+1]); ok {
				previousDigit = false
				position++
				continue
			}
		}
		return 0, errVersionSyntax
	}
	if digitCount == 0 {
		return 0, errVersionSyntax
	}
	if sign.Sign() < 0 {
		value.Neg(value)
	}
	if !value.IsInt64() {
		return 0, errVersionRange
	}
	return value.Int64(), nil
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
