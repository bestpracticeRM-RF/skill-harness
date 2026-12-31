package main

import (
	"encoding/base64"
	"errors"
	"math"
	"math/big"
	"regexp"
	"strconv"
	"strings"
	"unicode"

	"go.yaml.in/yaml/v3"
)

var (
	errYAMLDup    = errors.New("front-matter содержит повтор ключа YAML")
	errYAMLParse  = errors.New("front-matter не разбирается как YAML")
	errYAMLNotMap = errors.New("front-matter должен быть словарём")

	yamlNullRE      = regexp.MustCompile(`^(?:~|null|Null|NULL|)$`)
	yamlBoolRE      = regexp.MustCompile(`^(?:yes|Yes|YES|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|Off|OFF)$`)
	yamlIntRE       = regexp.MustCompile(`^(?:[-+]?0b[0-1_]+|[-+]?0[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)|[-+]?0x[0-9a-fA-F_]+|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+)$`)
	yamlFloatRE     = regexp.MustCompile(`^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+][0-9]+)?|\.[0-9][0-9_]*(?:[eE][-+][0-9]+)?|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$`)
	yamlTimestampRE = regexp.MustCompile(`^(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:[Tt]|[ \t]+)[0-9]{1,2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]*)?(?:[ \t]*(?:Z|[-+][0-9]{1,2}(?::[0-9]{2})?))?)$`)
)

type yamlBinary []byte

type yamlBigInt struct {
	value *big.Int
}

type yamlTimestamp string

type yamlPair struct {
	key, value *yaml.Node
}

func decodeYAMLMapping(raw string) (map[string]any, error) {
	var document yaml.Node
	if err := yaml.Unmarshal([]byte(raw), &document); err != nil {
		return nil, errYAMLParse
	}
	if len(document.Content) == 0 {
		return nil, errYAMLNotMap
	}
	value, err := yamlToValue(document.Content[0], 0)
	if err != nil {
		return nil, err
	}
	data, ok := value.(map[string]any)
	if !ok {
		return nil, errYAMLParse
	}
	return data, nil
}

func yamlDeref(node *yaml.Node) (*yaml.Node, error) {
	for depth := 0; node != nil && node.Kind == yaml.AliasNode; depth++ {
		if depth > 100 || node.Alias == nil {
			return nil, errYAMLParse
		}
		node = node.Alias
	}
	if node == nil {
		return nil, errYAMLParse
	}
	return node, nil
}

func yamlIsMergeKey(node *yaml.Node) bool {
	if node.Kind != yaml.ScalarNode {
		return false
	}
	if node.ShortTag() == "!!merge" || node.Tag == "!!merge" {
		return true
	}
	return node.Style == 0 && node.Value == "<<"
}

func flattenYAMLMap(node *yaml.Node, stack map[*yaml.Node]bool) ([]yamlPair, error) {
	node, err := yamlDeref(node)
	if err != nil {
		return nil, err
	}
	if node.Kind != yaml.MappingNode {
		return nil, errYAMLParse
	}
	if node.Style&yaml.TaggedStyle != 0 && node.ShortTag() != "!!map" {
		return nil, errYAMLParse
	}
	if stack[node] {
		return nil, errYAMLParse
	}
	stack[node] = true
	defer delete(stack, node)
	merged := []yamlPair{}
	explicit := []yamlPair{}
	for index := 0; index+1 < len(node.Content); index += 2 {
		keyNode := node.Content[index]
		valueNode := node.Content[index+1]
		if yamlIsMergeKey(keyNode) {
			target, err := yamlDeref(valueNode)
			if err != nil {
				return nil, err
			}
			switch target.Kind {
			case yaml.MappingNode:
				pairs, err := flattenYAMLMap(target, stack)
				if err != nil {
					return nil, err
				}
				merged = append(merged, pairs...)
			case yaml.SequenceNode:
				sub := make([][]yamlPair, 0, len(target.Content))
				for _, item := range target.Content {
					subTarget, err := yamlDeref(item)
					if err != nil {
						return nil, err
					}
					if subTarget.Kind != yaml.MappingNode {
						return nil, errYAMLParse
					}
					pairs, err := flattenYAMLMap(subTarget, stack)
					if err != nil {
						return nil, err
					}
					sub = append(sub, pairs)
				}
				for position := len(sub) - 1; position >= 0; position-- {
					merged = append(merged, sub[position]...)
				}
			default:
				return nil, errYAMLParse
			}
			continue
		}
		explicit = append(explicit, yamlPair{key: keyNode, value: valueNode})
	}
	return append(merged, explicit...), nil
}

func yamlToValue(node *yaml.Node, depth int) (any, error) {
	if depth > 1000 {
		return nil, errYAMLParse
	}
	node, err := yamlDeref(node)
	if err != nil {
		return nil, err
	}
	tagged := node.Style&yaml.TaggedStyle != 0
	switch node.Kind {
	case yaml.SequenceNode:
		if tagged && node.ShortTag() != "!!seq" {
			return nil, errYAMLParse
		}
	case yaml.MappingNode:
		if tagged && node.ShortTag() != "!!map" {
			return nil, errYAMLParse
		}
	}
	switch node.Kind {
	case yaml.MappingNode:
		pairs, err := flattenYAMLMap(node, map[*yaml.Node]bool{})
		if err != nil {
			return nil, err
		}
		result := map[string]any{}
		seen := map[string]bool{}
		for _, pair := range pairs {
			keyValue, err := yamlToValue(pair.key, depth+1)
			if err != nil {
				return nil, err
			}
			key, ok := keyValue.(string)
			if !ok {
				return nil, errYAMLParse
			}
			if seen[key] {
				return nil, errYAMLDup
			}
			seen[key] = true
			value, err := yamlToValue(pair.value, depth+1)
			if err != nil {
				return nil, err
			}
			result[key] = value
		}
		return result, nil
	case yaml.SequenceNode:
		items := make([]any, 0, len(node.Content))
		for _, child := range node.Content {
			value, err := yamlToValue(child, depth+1)
			if err != nil {
				return nil, err
			}
			items = append(items, value)
		}
		return items, nil
	case yaml.ScalarNode:
		return yamlScalar(node)
	default:
		return nil, errYAMLParse
	}
}

func yamlScalar(node *yaml.Node) (any, error) {
	tagged := node.Style&yaml.TaggedStyle != 0
	quoted := node.Style&(yaml.DoubleQuotedStyle|yaml.SingleQuotedStyle|yaml.LiteralStyle|yaml.FoldedStyle) != 0
	if !tagged {
		if quoted {
			return node.Value, nil
		}
		return yamlResolvePlain(node.Value)
	}
	switch node.ShortTag() {
	case "!!str":
		return node.Value, nil
	case "!!binary":
		cleaned := strings.Map(func(r rune) rune {
			if unicode.IsSpace(r) {
				return -1
			}
			return r
		}, node.Value)
		decoded, err := base64.StdEncoding.DecodeString(cleaned)
		if err != nil {
			return nil, errYAMLParse
		}
		return yamlBinary(decoded), nil
	case "!!int":
		return parseYAMLInt(node.Value)
	case "!!bool":
		return parseYAMLBool(node.Value)
	case "!!float":
		return parseYAMLFloat(node.Value)
	case "!!null":
		return nil, nil
	case "!!timestamp":
		return yamlTimestamp(node.Value), nil
	default:
		return nil, errYAMLParse
	}
}

func yamlResolvePlain(value string) (any, error) {
	switch {
	case yamlNullRE.MatchString(value):
		return nil, nil
	case yamlBoolRE.MatchString(value):
		return parseYAMLBool(value)
	case yamlIntRE.MatchString(value):
		return parseYAMLInt(value)
	case yamlFloatRE.MatchString(value):
		return parseYAMLFloat(value)
	case yamlTimestampRE.MatchString(value):
		return yamlTimestamp(value), nil
	default:
		return value, nil
	}
}

func parseYAMLBool(raw string) (bool, error) {
	switch strings.ToLower(raw) {
	case "yes", "true", "on":
		return true, nil
	case "no", "false", "off":
		return false, nil
	default:
		return false, errYAMLParse
	}
}

// parsePyInt mimics Python int(text, base) for strings whose underscores were
// already removed by YAML construct_yaml_int: surrounding whitespace, one
// leading sign, an optional base prefix, ASCII letters for base 16 and Unicode
// Nd decimal digits.
func parsePyInt(text string, base int) (*big.Int, error) {
	runes := []rune(strings.TrimSpace(text))
	if len(runes) == 0 {
		return nil, errYAMLParse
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
		return nil, errYAMLParse
	}
	if position+1 < len(runes) && runes[position] == '0' {
		prefix := runes[position+1]
		switch base {
		case 2:
			if prefix == 'b' || prefix == 'B' {
				position += 2
			}
		case 8:
			if prefix == 'o' || prefix == 'O' {
				position += 2
			}
		case 16:
			if prefix == 'x' || prefix == 'X' {
				position += 2
			}
		}
	}
	if position >= len(runes) {
		return nil, errYAMLParse
	}
	result := big.NewInt(0)
	baseBig := big.NewInt(int64(base))
	digits := 0
	for ; position < len(runes); position++ {
		char := runes[position]
		digit := 0
		if value, ok := unicodeDecimalDigit(char); ok {
			digit = value
		} else if base == 16 && char >= 'a' && char <= 'f' {
			digit = int(char-'a') + 10
		} else if base == 16 && char >= 'A' && char <= 'F' {
			digit = int(char-'A') + 10
		} else {
			return nil, errYAMLParse
		}
		if digit >= base {
			return nil, errYAMLParse
		}
		result.Mul(result, baseBig)
		result.Add(result, big.NewInt(int64(digit)))
		digits++
	}
	if digits == 0 {
		return nil, errYAMLParse
	}
	if sign.Sign() < 0 {
		result.Neg(result)
	}
	return result, nil
}

// parseYAMLInt follows PyYAML SafeConstructor.construct_yaml_int. It is used
// both for plain scalars already matched by the YAML 1.1 implicit int regex
// and for explicitly tagged !!int scalars.
func parseYAMLInt(raw string) (any, error) {
	value := strings.ReplaceAll(raw, "_", "")
	if value == "" {
		return nil, errYAMLParse
	}
	negative := value[0] == '-'
	if value[0] == '+' || value[0] == '-' {
		value = value[1:]
	}
	if value == "" {
		return nil, errYAMLParse
	}
	var result *big.Int
	var err error
	switch {
	case value == "0":
		result = big.NewInt(0)
	case strings.HasPrefix(value, "0b"):
		result, err = parsePyInt(value[2:], 2)
	case strings.HasPrefix(value, "0x"):
		result, err = parsePyInt(value[2:], 16)
	case value[0] == '0':
		result, err = parsePyInt(value, 8)
	case strings.Contains(value, ":"):
		parts := strings.Split(value, ":")
		if len(parts) > 1000 {
			return nil, errYAMLParse
		}
		result = big.NewInt(0)
		for _, part := range parts {
			number, parseErr := parsePyInt(part, 10)
			if parseErr != nil {
				return nil, errYAMLParse
			}
			result.Mul(result, big.NewInt(60))
			result.Add(result, number)
		}
	default:
		result, err = parsePyInt(value, 10)
	}
	if err != nil {
		return nil, errYAMLParse
	}
	if negative {
		result.Neg(result)
	}
	if result.IsInt64() {
		return result.Int64(), nil
	}
	return yamlBigInt{value: result}, nil
}

func parseYAMLFloat(raw string) (float64, error) {
	value := strings.ReplaceAll(raw, "_", "")
	sign := 1.0
	if strings.HasPrefix(value, "-") {
		sign = -1
		value = value[1:]
	} else if strings.HasPrefix(value, "+") {
		value = value[1:]
	}
	lower := strings.ToLower(value)
	switch {
	case lower == ".inf":
		return sign * math.Inf(1), nil
	case lower == ".nan":
		return math.NaN(), nil
	case strings.Contains(value, ":"):
		parts := strings.Split(value, ":")
		base := 1.0
		total := 0.0
		for index := len(parts) - 1; index >= 0; index-- {
			part, err := strconv.ParseFloat(parts[index], 64)
			if err != nil {
				return 0, errYAMLParse
			}
			total += part * base
			base *= 60
		}
		return sign * total, nil
	default:
		number, err := strconv.ParseFloat(value, 64)
		if err != nil {
			return 0, errYAMLParse
		}
		return sign * number, nil
	}
}
