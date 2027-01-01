package main

import (
	"cmp"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"
)

const (
	matchMaxTop        = 100
	matchMaxQueryRunes = 4096
	matchMaxStdinBytes = 16384
)

const matchUsage = `Использование: skill-harness match [--root DIR] [--skills-dir DIR] [--top N] [--json] [--] ЗАПРОС

Найти кандидатов среди локальных скиллов по текстовому запросу.
  --root DIR        корень проекта
  --skills-dir DIR  каталог скиллов относительно корня, по умолчанию skills
  --top N           показать не больше N кандидатов, от 1 до 100, по умолчанию 3
  --json            вывести машинный отчёт
  --                завершить разбор флагов перед запросом
  -                 прочитать запрос из стандартного ввода до EOF

Запрос — один позиционный аргумент до 4096 кодовых точек. Для чувствительных
запросов используйте ` + "`-`" + `, чтобы не передавать текст в аргументах процесса.
`

var matchEnvTerms = map[string]bool{"prod": true, "dev": true, "staging": true}

var matchSubjectVocabulary = func() map[string]bool {
	result := map[string]bool{}
	for _, canonical := range vocab.aliases {
		if canonical == "" || vocab.actions[canonical] ||
			canonical == "not" || matchEnvTerms[canonical] {
			continue
		}
		result[canonical] = true
	}
	return result
}()

type matchError struct {
	code    int
	message string
}

func (e *matchError) Error() string { return e.message }

func matchErr(message string) error { return &matchError{code: 2, message: message} }

func matchCollectionError(name string) error {
	if name != "" && validName(name) {
		return &matchError{code: 1, message: "повреждённая коллекция скиллов: " + name}
	}
	return &matchError{code: 1, message: "повреждённая коллекция скиллов"}
}

type matchOptions struct {
	root, skills string
	top          int
	asJSON       bool
	help         bool
	query        string
}

type matchSkill struct {
	name        string
	version     int64
	effects     string
	description string
	triggers    []string
	notFor      []string
}

type matchEntry struct {
	Name    string `json:"name"`
	Version int64  `json:"version"`
	Effects string `json:"effects"`
	Score   int    `json:"score"`
	Reason  string `json:"reason"`
}

type matchResult struct {
	SchemaVersion int          `json:"schema_version"`
	Status        string       `json:"status"`
	Total         int          `json:"total"`
	Matches       []matchEntry `json:"matches"`
}

func parseMatchBool(value string) (bool, error) {
	switch value {
	case "1", "t", "T", "TRUE", "true", "True":
		return true, nil
	case "0", "f", "F", "FALSE", "false", "False":
		return false, nil
	default:
		return false, matchErr("неверные аргументы")
	}
}

func parseMatchTop(value string) (int, error) {
	if value == "" {
		return 0, matchErr("неверные аргументы")
	}
	for _, char := range value {
		if char < '0' || char > '9' {
			return 0, matchErr("неверные аргументы")
		}
	}
	significant := strings.TrimLeft(value, "0")
	if significant == "" || len(significant) > 3 {
		return 0, matchErr("неверные аргументы")
	}
	number, err := strconv.Atoi(significant)
	if err != nil || number < 1 || number > matchMaxTop {
		return 0, matchErr("неверные аргументы")
	}
	return number, nil
}

func parseMatchArgs(args []string, defaultRoot string) (matchOptions, error) {
	options := matchOptions{root: defaultRoot, skills: "skills", top: 3}
	var positional []string
	optionsEnded := false
	for index := 0; index < len(args); index++ {
		arg := args[index]
		if !optionsEnded && arg == "--" {
			optionsEnded = true
			continue
		}
		if !optionsEnded && arg == "-" {
			positional = append(positional, arg)
			continue
		}
		if !optionsEnded && (arg == "-h" || arg == "--help" || arg == "-help") {
			options.help = true
			return options, nil
		}
		if !optionsEnded && strings.HasPrefix(arg, "-") && arg != "" {
			raw := strings.TrimPrefix(arg, "-")
			if strings.HasPrefix(raw, "-") {
				raw = raw[1:]
			}
			if raw == "" {
				return options, matchErr("неверные аргументы")
			}
			name, value, hasValue := strings.Cut(raw, "=")
			switch name {
			case "json":
				if hasValue {
					parsed, err := parseMatchBool(value)
					if err != nil {
						return options, err
					}
					options.asJSON = parsed
				} else {
					options.asJSON = true
				}
			case "root", "skills-dir", "top":
				if !hasValue {
					if index+1 >= len(args) {
						return options, matchErr("неверные аргументы")
					}
					index++
					value = args[index]
				}
				switch name {
				case "root":
					options.root = value
				case "skills-dir":
					options.skills = value
				case "top":
					top, err := parseMatchTop(value)
					if err != nil {
						return options, err
					}
					options.top = top
				}
			default:
				return options, matchErr("неверные аргументы")
			}
			continue
		}
		positional = append(positional, arg)
	}
	if len(positional) == 0 {
		return options, matchErr("нужен запрос")
	}
	if len(positional) > 1 {
		return options, matchErr("лишние аргументы")
	}
	options.query = positional[0]
	return options, nil
}

func readMatchQuery(argument string) (string, error) {
	bad := matchErr("недопустимый запрос")
	var text string
	if argument == "-" {
		data, err := io.ReadAll(io.LimitReader(os.Stdin, matchMaxStdinBytes+1))
		if err != nil || len(data) > matchMaxStdinBytes || !utf8.Valid(data) {
			return "", bad
		}
		text = string(data)
	} else {
		if !utf8.ValidString(argument) {
			return "", bad
		}
		text = argument
	}
	if utf8.RuneCountInString(text) > matchMaxQueryRunes || strings.ContainsRune(text, 0) {
		return "", bad
	}
	hasLetterOrNumber := false
	for _, char := range text {
		if unicode.IsLetter(char) || unicode.IsNumber(char) {
			hasLetterOrNumber = true
			break
		}
	}
	if !hasLetterOrNumber {
		return "", bad
	}
	return text, nil
}

func loadMatchSkills(skillsDir string) ([]matchSkill, error) {
	info, err := os.Lstat(skillsDir)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, matchErr("каталог скиллов не найден")
	}
	if err != nil {
		return nil, matchErr("каталог скиллов недоступен")
	}
	if info.Mode()&os.ModeSymlink != 0 {
		return nil, matchCollectionError(filepath.Base(filepath.Clean(skillsDir)))
	}
	if !info.IsDir() {
		return nil, matchErr("каталог скиллов недоступен")
	}
	entries, err := os.ReadDir(skillsDir)
	if err != nil {
		return nil, matchErr("каталог скиллов недоступен")
	}
	var names []string
	for _, entry := range entries {
		name := entry.Name()
		if strings.HasPrefix(name, ".") || strings.HasPrefix(name, "_") {
			continue
		}
		itemInfo, err := os.Lstat(filepath.Join(skillsDir, name))
		if err != nil {
			return nil, matchErr("каталог скиллов недоступен")
		}
		if itemInfo.Mode()&os.ModeSymlink != 0 {
			return nil, matchCollectionError(name)
		}
		if itemInfo.IsDir() {
			names = append(names, name)
		}
	}
	if len(names) == 0 {
		return nil, matchErr("каталог скиллов пуст")
	}
	slices.Sort(names)
	skills := make([]matchSkill, 0, len(names))
	for _, name := range names {
		skillDir := filepath.Join(skillsDir, name)
		dirInfo, err := os.Lstat(skillDir)
		if err != nil {
			return nil, matchErr("каталог скиллов недоступен")
		}
		if dirInfo.Mode()&os.ModeSymlink != 0 {
			return nil, matchCollectionError(name)
		}
		if !dirInfo.IsDir() {
			return nil, matchErr("каталог скиллов недоступен")
		}
		skillFile := filepath.Join(skillDir, "SKILL.md")
		fileInfo, err := os.Lstat(skillFile)
		if errors.Is(err, fs.ErrNotExist) {
			return nil, matchCollectionError(name)
		}
		if err != nil {
			return nil, matchErr("ошибка чтения скилла")
		}
		if fileInfo.Mode()&os.ModeSymlink != 0 || !fileInfo.Mode().IsRegular() {
			return nil, matchCollectionError(name)
		}
		content, err := os.ReadFile(skillFile)
		if err != nil {
			return nil, matchErr("ошибка чтения скилла")
		}
		if !utf8.Valid(content) {
			return nil, matchCollectionError(name)
		}
		text := strings.ReplaceAll(string(content), "\r\n", "\n")
		data, _, err := frontMatterText(text)
		if err != nil {
			return nil, matchCollectionError(name)
		}
		issues := problems{root: skillsDir}
		issues.contractData(skillFile, name, data, false)
		if issues.errors > 0 {
			return nil, matchCollectionError(name)
		}
		view, ok := buildContractView(data)
		if !ok {
			return nil, matchCollectionError(name)
		}
		skills = append(skills, matchSkill{
			name:        name,
			version:     view.version,
			effects:     view.strings["effects"],
			description: view.strings["description"],
			triggers:    append([]string(nil), view.lists["triggers"]...),
			notFor:      append([]string(nil), view.lists["not_for"]...),
		})
	}
	return skills, nil
}

func matchProfileEnvTerms(profile triggerProfile) map[string]bool {
	result := map[string]bool{}
	for term := range profile.terms {
		if matchEnvTerms[term] {
			result[term] = true
		}
	}
	return result
}

func matchEnvConflict(left, right triggerProfile) bool {
	leftEnv := matchProfileEnvTerms(left)
	rightEnv := matchProfileEnvTerms(right)
	return len(leftEnv) > 0 && len(rightEnv) > 0 && !intersects(leftEnv, rightEnv)
}

func matchProfileSubjectTerms(profile triggerProfile) map[string]bool {
	result := map[string]bool{}
	for term := range profile.terms {
		if matchSubjectVocabulary[term] {
			result[term] = true
		}
	}
	return result
}

func matchTermsWithoutStatus(terms map[string]bool) map[string]bool {
	result := map[string]bool{}
	for term := range terms {
		if term != "status" {
			result[term] = true
		}
	}
	return result
}

func matchTopicMismatch(left, right triggerProfile) bool {
	leftSubjects := matchProfileSubjectTerms(left)
	rightSubjects := matchProfileSubjectTerms(right)
	if len(leftSubjects) == 0 || len(rightSubjects) == 0 {
		return false
	}
	leftSelected, rightSelected := leftSubjects, rightSubjects
	leftWithoutStatus := matchTermsWithoutStatus(leftSubjects)
	rightWithoutStatus := matchTermsWithoutStatus(rightSubjects)
	if len(leftWithoutStatus) > 0 && len(rightWithoutStatus) > 0 {
		leftSelected, rightSelected = leftWithoutStatus, rightWithoutStatus
	}
	if intersects(leftSelected, rightSelected) {
		return false
	}
	if (leftSelected["database"] && rightSelected["postgres"]) ||
		(leftSelected["postgres"] && rightSelected["database"]) {
		return false
	}
	return true
}

func matchPhraseScore(queryNormalized string, queryProfile triggerProfile, rawPhrase string, checkTopic bool) (int, bool) {
	phraseNormalized := normalizePhrase(rawPhrase)
	phraseProfile := features(phraseNormalized)
	if matchEnvConflict(queryProfile, phraseProfile) {
		return 0, true
	}
	if phraseNormalized == queryNormalized {
		return 100, false
	}
	if checkTopic && matchTopicMismatch(queryProfile, phraseProfile) {
		return 0, false
	}
	score := similarity(queryProfile, phraseProfile)
	if score > 99 {
		score = 99
	}
	return score, false
}

func matchSkills(skills []matchSkill, query string, top int) matchResult {
	queryNormalized := normalizePhrase(query)
	queryProfile := features(queryNormalized)
	candidates := make([]matchEntry, 0)
	for _, skill := range skills {
		triggerBest := 0
		allTriggersConflict := len(skill.triggers) > 0
		for _, phrase := range skill.triggers {
			score, conflict := matchPhraseScore(queryNormalized, queryProfile, phrase, true)
			if !conflict {
				allTriggersConflict = false
			}
			if score > triggerBest {
				triggerBest = score
			}
		}
		excludeBest := 0
		for _, phrase := range skill.notFor {
			score, _ := matchPhraseScore(queryNormalized, queryProfile, phrase, false)
			if score > excludeBest {
				excludeBest = score
			}
		}
		descriptionProfile := features(normalizePhrase(skill.description))
		descriptionScore := 0
		if !allTriggersConflict && !matchEnvConflict(queryProfile, descriptionProfile) &&
			!matchTopicMismatch(queryProfile, descriptionProfile) {
			descriptionScore = 80 * similarity(queryProfile, descriptionProfile) / 100
		}
		totalScore := max(triggerBest, descriptionScore)
		reason := "description"
		if triggerBest == 100 {
			reason = "exact_trigger"
		} else if triggerBest >= descriptionScore {
			reason = "similar_trigger"
		}
		if excludeBest == 100 || (excludeBest >= 75 && excludeBest >= totalScore) {
			continue
		}
		if totalScore < 60 {
			continue
		}
		candidates = append(candidates, matchEntry{
			Name:    skill.name,
			Version: skill.version,
			Effects: skill.effects,
			Score:   totalScore,
			Reason:  reason,
		})
	}
	slices.SortStableFunc(candidates, func(left, right matchEntry) int {
		if left.Score != right.Score {
			return cmp.Compare(right.Score, left.Score)
		}
		return strings.Compare(left.Name, right.Name)
	})
	total := len(candidates)
	status := "no_match"
	if total == 1 {
		status = "matched"
	} else if total >= 2 {
		if candidates[0].Score == 100 {
			if candidates[1].Score < 100 {
				status = "matched"
			} else {
				status = "ambiguous"
			}
		} else if candidates[0].Score-candidates[1].Score <= 5 {
			status = "ambiguous"
		} else {
			status = "matched"
		}
	}
	if top > total {
		top = total
	}
	matches := make([]matchEntry, top)
	copy(matches, candidates[:top])
	return matchResult{SchemaVersion: 1, Status: status, Total: total, Matches: matches}
}

func renderMatchText(result matchResult) string {
	if result.Status == "no_match" {
		return "no_match (0/0)\n"
	}
	lines := []string{fmt.Sprintf("%s (%d/%d)", result.Status, len(result.Matches), result.Total)}
	for index, item := range result.Matches {
		lines = append(lines, fmt.Sprintf("%d. %s [%d%%] %s v%d effects=%s",
			index+1, item.Name, item.Score, item.Reason, item.Version, item.Effects))
	}
	return strings.Join(lines, "\n") + "\n"
}

func writeMatchStdout(output string) int {
	if _, err := os.Stdout.WriteString(output); err != nil {
		fmt.Fprintln(os.Stderr, "ERROR: ошибка записи результата")
		return 2
	}
	return 0
}

func (p paths) matchCommand(args []string) int {
	prepareMatchOutput()
	options, err := parseMatchArgs(args, p.root)
	if err != nil {
		if match, ok := err.(*matchError); ok && match.code == 1 {
			fmt.Fprintln(os.Stderr, "ERROR:", match.message)
			return 1
		}
		fmt.Fprintln(os.Stderr, "ERROR:", err)
		return 2
	}
	if options.help {
		return writeMatchStdout(matchUsage)
	}
	root, err := filepath.Abs(options.root)
	if err != nil {
		fmt.Fprintln(os.Stderr, "ERROR: неверный корень")
		return 2
	}
	skillsDir := options.skills
	if filepath.IsAbs(skillsDir) {
		skillsDir = filepath.Clean(skillsDir)
	} else {
		skillsDir = filepath.Join(root, skillsDir)
	}
	query, err := readMatchQuery(options.query)
	if err != nil {
		fmt.Fprintln(os.Stderr, "ERROR:", err)
		return 2
	}
	skills, err := loadMatchSkills(skillsDir)
	if err != nil {
		if match, ok := err.(*matchError); ok {
			fmt.Fprintln(os.Stderr, "ERROR:", match.message)
			return match.code
		}
		fmt.Fprintln(os.Stderr, "ERROR: внутренняя ошибка")
		return 2
	}
	result := matchSkills(skills, query, options.top)
	if options.asJSON {
		var output strings.Builder
		encoder := json.NewEncoder(&output)
		encoder.SetIndent("", "  ")
		encoder.SetEscapeHTML(false)
		if err := encoder.Encode(result); err != nil {
			fmt.Fprintln(os.Stderr, "ERROR: внутренняя ошибка")
			return 2
		}
		return writeMatchStdout(output.String())
	}
	return writeMatchStdout(renderMatchText(result))
}
