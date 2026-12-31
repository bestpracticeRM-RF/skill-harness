package main

import (
	"errors"
	"fmt"
	"io/fs"
	"maps"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"

	"go.yaml.in/yaml/v3"
	"golang.org/x/text/cases"
)

var (
	nameRE          = regexp.MustCompile(`^[a-z0-9]+(-[a-z0-9]+)*$`)
	headingRE       = regexp.MustCompile(`(?m)^#{1,6} `)
	linkRE          = regexp.MustCompile(`\[[^\]]*\]\(([^)\s]+)\)`)
	driveRE         = regexp.MustCompile(`^[a-zA-Z]:`)
	selectionFields = []string{"triggers", "not_for"}
	otherRequired   = []string{"name", "description", "version", "effects", "allowed_tools", "inputs", "outputs", "stop_conditions", "forbidden"}
	required        = append(otherRequired, selectionFields...)
	optional        = []string{"approval", "checks"}
	approvalTools   = map[string]bool{
		"read": false, "python": false, "helm-render": false, "git-read": false,
		"kubectl-read": true, "write": true, "shell": true, "git-write": true, "kubectl-write": true, "network": true,
	}
)

type problems struct {
	root                      string
	errors, warnings, reviews int
	messages                  []string
}

func (p *problems) add(level, path, format string, args ...any) {
	switch level {
	case "ERROR":
		p.errors++
	case "WARN":
		p.warnings++
	case "REVIEW":
		p.reviews++
	}
	if rel, err := filepath.Rel(p.root, path); err == nil && filepath.IsLocal(rel) {
		path = rel
	}
	p.messages = append(p.messages, fmt.Sprintf("%s %s: %s", level, filepath.ToSlash(path), fmt.Sprintf(format, args...)))
}

func (p *problems) err(path, format string, args ...any)  { p.add("ERROR", path, format, args...) }
func (p *problems) warn(path, format string, args ...any) { p.add("WARN", path, format, args...) }

func readText(path string) (string, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	if !utf8.Valid(b) {
		return "", errors.New("файл не в UTF-8")
	}
	return strings.ReplaceAll(string(b), "\r\n", "\n"), nil
}

// PyYAML resolves plain YAML 1.1 booleans. Quoted and explicitly tagged
// strings must stay strings, including in the approval list.
func matchPythonBooleans(node *yaml.Node) {
	if node.Kind == yaml.ScalarNode && node.Style == 0 && node.Tag == "!!str" {
		switch node.Value {
		case "yes", "Yes", "YES", "on", "On", "ON":
			node.Tag, node.Value = "!!bool", "true"
		case "no", "No", "NO", "off", "Off", "OFF":
			node.Tag, node.Value = "!!bool", "false"
		}
	}
	for _, child := range node.Content {
		matchPythonBooleans(child)
	}
}

func frontMatter(path string) (map[string]any, string, error) {
	text, err := readText(path)
	if err != nil {
		return nil, "", err
	}
	return frontMatterText(text)
}

func frontMatterText(text string) (map[string]any, string, error) {
	lines := strings.Split(text, "\n")
	if strings.TrimSpace(lines[0]) != "---" {
		return nil, "", errors.New("файл должен начинаться со строки ---")
	}
	for i := 1; i < len(lines); i++ {
		if strings.TrimRight(lines[i], " \t") != "---" {
			continue
		}
		var data map[string]any
		var document yaml.Node
		err := yaml.Unmarshal([]byte(strings.Join(lines[1:i], "\n")), &document)
		if err == nil {
			matchPythonBooleans(&document)
			err = document.Decode(&data)
		}
		if err != nil {
			if strings.Contains(err.Error(), "already defined") {
				return nil, "", errors.New("front-matter содержит повтор ключа YAML")
			}
			return nil, "", errors.New("front-matter не разбирается как YAML")
		}
		if data == nil {
			return nil, "", errors.New("front-matter должен быть словарём")
		}
		return data, strings.Join(lines[i+1:], "\n"), nil
	}
	return nil, "", errors.New("front-matter не закрыт строкой ---")
}

func isLink(path string) bool {
	info, err := os.Lstat(path)
	return err == nil && info.Mode()&os.ModeSymlink != 0
}

func regular(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.Mode().IsRegular()
}

func validName(name string) bool { return len(name) <= 64 && nameRE.MatchString(name) }

func (p paths) skillFile(name string) (string, error) {
	if !validName(name) {
		return "", errors.New("нужно имя скилла без пути")
	}
	path := filepath.Join(p.skills, name, "SKILL.md")
	if isLink(filepath.Dir(path)) || isLink(path) || !regular(path) {
		return "", errors.New("скилла нет в выбранном каталоге или указан симлинк")
	}
	return path, nil
}

func readVersion(path string) (int, error) {
	data, _, err := frontMatter(path)
	if err != nil {
		return 0, err
	}
	if data["name"] != filepath.Base(filepath.Dir(path)) {
		return 0, errors.New("поле name не совпадает с каталогом")
	}
	v, ok := data["version"].(int)
	if !ok || v < 1 {
		return 0, errors.New("нужна целочисленная версия от 1")
	}
	return v, nil
}

func (p paths) skillNames(withFile bool) (map[string]bool, error) {
	entries, err := os.ReadDir(p.skills)
	if err != nil {
		return nil, err
	}
	names := map[string]bool{}
	for _, entry := range entries {
		name := entry.Name()
		if strings.HasPrefix(name, ".") || strings.HasPrefix(name, "_") {
			continue
		}
		dir := filepath.Join(p.skills, name)
		if info, err := os.Stat(dir); err == nil && info.IsDir() && (!withFile || regular(filepath.Join(dir, "SKILL.md"))) {
			names[name] = true
		}
	}
	return names, nil
}

func (p *problems) stringList(path, key string, value any) []string {
	raw, ok := value.([]any)
	if !ok || len(raw) == 0 {
		p.err(path, "поле %s: нужен непустой список", key)
		return nil
	}
	seen := map[string]bool{}
	var list []string
	for _, item := range raw {
		text, ok := item.(string)
		if !ok || strings.TrimSpace(text) == "" {
			p.err(path, "поле %s: элементы должны быть непустыми строками", key)
			continue
		}
		if utf8.RuneCountInString(text) > 300 {
			p.err(path, "поле %s: элемент длиннее 300 символов", key)
		}
		if seen[text] {
			p.err(path, "поле %s: дубликат «%s»", key, text)
		}
		seen[text] = true
		list = append(list, text)
	}
	return list
}

func normalizePhrase(text string) string {
	return cases.Fold().String(strings.Join(strings.Fields(text), " "))
}

// Each skill contributes at most once per normalized phrase.
func (p *problems) selection(path string, data map[string]any) skillSelection {
	phrases := map[string]map[string]bool{}
	for _, field := range selectionFields {
		phrases[field] = map[string]bool{}
		value, ok := data[field]
		if !ok {
			p.err(path, "нет обязательного поля: %s", field)
			continue
		}
		for _, phrase := range p.stringList(path, field, value) {
			phrases[field][normalizePhrase(phrase)] = true
		}
	}
	for _, phrase := range slices.Sorted(maps.Keys(phrases["triggers"])) {
		if phrases["not_for"][phrase] {
			p.err(path, "поля triggers и not_for пересекаются: «%s»", phrase)
			break
		}
	}
	return skillSelection{phrases["triggers"], phrases["not_for"]}
}

func (p *problems) contract(path string, data map[string]any) skillSelection {
	return p.contractData(path, filepath.Base(filepath.Dir(path)), data, true)
}

func (p *problems) contractData(path, dirName string, data map[string]any, checkFiles bool) skillSelection {
	for _, key := range slices.Sorted(maps.Keys(data)) {
		if !slices.Contains(required, key) && !slices.Contains(optional, key) {
			p.err(path, "неизвестное поле контракта: %s", key)
		}
	}
	for _, key := range otherRequired {
		if _, ok := data[key]; !ok {
			p.err(path, "нет обязательного поля: %s", key)
		}
	}
	if value, ok := data["name"]; ok {
		name, _ := value.(string)
		if !validName(name) {
			p.err(path, "поле name: нужны строчные латинские буквы и цифры, разделённые одиночными дефисами, до 64 символов")
		}
		if name != dirName {
			p.err(path, "поле name не совпадает с именем каталога")
		}
	}
	if value, ok := data["description"]; ok {
		s, _ := value.(string)
		switch {
		case strings.TrimSpace(s) == "":
			p.err(path, "поле description: нужна непустая строка")
		case utf8.RuneCountInString(s) > 1024:
			p.err(path, "поле description: длиннее 1024 символов")
		case strings.ContainsAny(s, "<>"):
			p.err(path, "поле description: угловые скобки запрещены")
		}
	}
	if value, ok := data["version"]; ok {
		if v, ok := value.(int); !ok || v < 1 {
			p.err(path, "поле version: нужно целое число не меньше 1")
		}
	}
	effects, _ := data["effects"].(string)
	if _, ok := data["effects"]; ok && effects != "none" && effects != "local" && effects != "external" {
		p.err(path, "поле effects: допустимы none, local, external")
	}
	lists := map[string][]string{}
	for _, field := range []string{"inputs", "outputs", "stop_conditions", "forbidden", "allowed_tools", "approval", "checks"} {
		if value, ok := data[field]; ok {
			lists[field] = p.stringList(path, field, value)
		}
	}
	approval := effects == "external"
	for _, tool := range lists["allowed_tools"] {
		needed, ok := approvalTools[tool]
		if !ok {
			p.err(path, "поле allowed_tools: неизвестный инструмент «%s»", tool)
		}
		approval = approval || needed
	}
	if _, present := data["approval"]; approval && !present {
		p.err(path, "поле approval: обязательно для внешних эффектов и инструментов с подтверждением")
	}
	if checkFiles {
		for _, check := range lists["checks"] {
			target, ok := localTarget(filepath.Dir(path), check)
			switch {
			case !ok:
				p.err(path, "поле checks: путь выходит за каталог скилла: %s", check)
			case !regular(target):
				p.err(path, "поле checks: файл не найден: %s", check)
			case filepath.Ext(target) == ".py":
				p.checkSyntax(target)
			}
		}
	}
	return p.selection(path, data)
}

// Check both the portable spelling and the real destination, including symlinks.
func localTarget(dir, name string) (string, bool) {
	if strings.Contains(name, `\`) || driveRE.MatchString(name) || !filepath.IsLocal(name) {
		return "", false
	}
	base, err := filepath.EvalSymlinks(dir)
	if err != nil {
		return "", false
	}
	path, err := filepath.EvalSymlinks(base + string(filepath.Separator) + name)
	if errors.Is(err, fs.ErrNotExist) {
		return filepath.Join(base, name), true
	}
	if err != nil {
		return "", false
	}
	rel, err := filepath.Rel(base, path)
	return path, err == nil && filepath.IsLocal(rel)
}

func (p *problems) body(path, body string) {
	if strings.TrimSpace(body) == "" {
		p.err(path, "тело файла пустое")
		return
	}
	if strings.Contains(body, "{{") || strings.Contains(body, "}}") {
		p.err(path, "в теле остались шаблонные метки {{…}}")
	}
	if !headingRE.MatchString(body) {
		p.err(path, "в теле нет ни одного заголовка")
	}
	dir := filepath.Dir(path)
	linked := map[string]bool{}
	for _, m := range linkRE.FindAllStringSubmatch(body, -1) {
		href := m[1]
		if strings.HasPrefix(href, "http://") || strings.HasPrefix(href, "https://") || strings.HasPrefix(href, "mailto:") {
			continue
		}
		name, _, _ := strings.Cut(href, "#")
		name, _, _ = strings.Cut(name, "?")
		if name == "" {
			continue
		}
		if clean, err := url.PathUnescape(name); err == nil {
			name = clean
		}
		local, ok := localTarget(dir, name)
		if !ok {
			p.err(path, "ссылка выходит за каталог скилла: %s", href)
			continue
		}
		if _, err := os.Stat(local); err != nil {
			p.err(path, "ссылка указывает на несуществующий файл: %s", href)
			continue
		}
		linked[local] = true
	}
	for _, folder := range []string{"references", "scripts", "assets"} {
		root, ok := localTarget(dir, folder)
		if !ok {
			p.err(path, "папка %s выходит за каталог скилла", folder)
			continue
		}
		if info, err := os.Stat(root); err != nil || !info.IsDir() {
			continue
		}
		err := filepath.WalkDir(root, func(file string, d fs.DirEntry, err error) error {
			if err != nil {
				return err
			}
			if strings.HasPrefix(d.Name(), ".") || d.Name() == "__pycache__" {
				if d.IsDir() {
					return filepath.SkipDir
				}
				return nil
			}
			if !d.IsDir() && regular(file) {
				resolved, err := filepath.EvalSymlinks(file)
				if err != nil {
					return err
				}
				if !linked[resolved] {
					p.warn(file, "ресурс не подключён ссылкой из SKILL.md")
				}
			}
			return nil
		})
		if err != nil {
			p.err(path, "папка %s не читается", folder)
		}
	}
}

type validationOptions struct {
	strict, skipRegress, conflictsOnly bool
}

func (p paths) validate(opts validationOptions) ([]testCase, int) {
	names, err := p.skillNames(false)
	if err != nil {
		return nil, fail(err)
	}
	if len(names) == 0 {
		return nil, fail("в каталоге нет скиллов")
	}
	issues := problems{root: p.root}
	sorted := slices.Sorted(maps.Keys(names))
	owners := map[string][]string{}
	selections := map[string]skillSelection{}
	for _, name := range sorted {
		dir := filepath.Join(p.skills, name)
		path := filepath.Join(dir, "SKILL.md")
		if isLink(dir) || isLink(path) {
			issues.err(dir, "каталог скилла и SKILL.md не могут быть симлинками")
			continue
		}
		if !regular(path) {
			issues.err(dir, "нет файла SKILL.md")
			continue
		}
		data, body, err := frontMatter(path)
		if err != nil {
			issues.err(path, "%v", err)
			continue
		}
		if opts.conflictsOnly {
			selections[name] = issues.selection(path, data)
		} else {
			selections[name] = issues.contract(path, data)
			issues.body(path, body)
		}
		for phrase := range selections[name].triggers {
			owners[phrase] = append(owners[phrase], name)
		}
	}
	for _, phrase := range slices.Sorted(maps.Keys(owners)) {
		if skills := owners[phrase]; len(skills) > 1 {
			issues.err(p.skills, "общий триггер «%s» — %s", phrase, strings.Join(skills, ", "))
		}
	}
	for _, hit := range reviewOverlaps(selections) {
		issues.add("REVIEW", p.skills, "похожие триггеры (%d%%) — %s «%s», %s «%s»",
			hit.score, hit.left, hit.first, hit.right, hit.second)
	}
	var cases []testCase
	if !opts.conflictsOnly && !opts.skipRegress {
		cases = issues.regressions(p.regress, names)
		active := map[string]bool{}
		for _, c := range cases {
			active[c.skill] = true
		}
		for _, name := range sorted {
			if !active[name] {
				issues.warn(filepath.Join(p.skills, name, "SKILL.md"), "нет ни одного активного регрессионного случая")
			}
		}
	}
	for _, msg := range issues.messages {
		fmt.Println(msg)
	}
	fmt.Printf("Скиллов: %d, ошибок: %d, предупреждений: %d", len(names), issues.errors, issues.warnings)
	if issues.reviews > 0 {
		fmt.Printf(", на ревью: %d", issues.reviews)
	}
	fmt.Println()
	if issues.errors > 0 || opts.strict && issues.warnings > 0 {
		return cases, 1
	}
	return cases, 0
}
