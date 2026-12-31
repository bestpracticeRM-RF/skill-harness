package main

import (
	"bytes"
	"errors"
	"fmt"
	"maps"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

const diffUsage = `Использование: skill-harness diff --base REV [--head REV] [--root DIR] [--skills-dir DIR] [--json]

Сравнить контракты, тела и ресурсы скиллов в двух коммитах Git.
  --base REV        обязательная база сравнения
  --head REV        конечная ревизия, по умолчанию HEAD
  --root DIR        корень рабочей копии Git
  --skills-dir DIR  каталог скиллов относительно корня, по умолчанию skills
  --json            вывести машинный отчёт

Ревизии сравниваются как два конечных снимка, без подмены на merge-base.
`

var (
	diffSHA   = regexp.MustCompile(`^[0-9a-f]{40,64}$`)
	diffDrive = regexp.MustCompile(`^[A-Za-z]:`)
)

type diffFinding struct {
	Level string  `json:"level"`
	Code  string  `json:"code"`
	Field *string `json:"field"`
	Side  *string `json:"side"`
	Count int     `json:"count"`
}

type diffSummary struct {
	Added    int `json:"added"`
	Removed  int `json:"removed"`
	Modified int `json:"modified"`
	Invalid  int `json:"invalid"`
	Errors   int `json:"errors"`
	Reviews  int `json:"reviews"`
}

type diffSkill struct {
	Name          string        `json:"name"`
	Status        string        `json:"status"`
	BaseVersion   *int64        `json:"base_version"`
	HeadVersion   *int64        `json:"head_version"`
	ChangedFields []string      `json:"changed_fields"`
	BodyChanged   bool          `json:"body_changed"`
	ModeChanged   bool          `json:"mode_changed"`
	ChangedFiles  []string      `json:"changed_files"`
	Findings      []diffFinding `json:"findings"`
}

type diffReport struct {
	SchemaVersion int         `json:"schema_version"`
	Base          string      `json:"base"`
	Head          string      `json:"head"`
	Summary       diffSummary `json:"summary"`
	Skills        []diffSkill `json:"skills"`
}

type gitEntry struct {
	mode, obj string
}

type treeEntry struct {
	mode, kind, obj, path string
}

type rawSkill struct {
	tree               bool
	unsupported        int
	childUnsupported   bool
	skillMD            *gitEntry
	skillMDUnsupported bool
	missingContract    bool
	resources          map[string]gitEntry
}

type treeSnapshot struct {
	present        bool
	unsupportedDir bool
	skills         map[string]*rawSkill
}

type contractView struct {
	version  int64
	strings  map[string]string
	lists    map[string][]string
	has      map[string]bool
}

type sideSkill struct {
	issues    map[string]int
	valid     bool
	version   int64
	view      *contractView
	body      string
	mode      string
	resources map[string]gitEntry
}

type sideSnapshot struct {
	present     bool
	unavailable bool
	skills      map[string]*sideSkill
}

func strPtr(value string) *string { return &value }

func int64Ptr(value int64) *int64 { return &value }

func normalizeSkillsDir(raw string) (string, error) {
	if raw == "" || strings.Contains(raw, `\`) || strings.ContainsRune(raw, 0) {
		return "", errors.New("недопустимый путь --skills-dir")
	}
	if strings.HasPrefix(raw, "/") || diffDrive.MatchString(raw) {
		return "", errors.New("недопустимый путь --skills-dir")
	}
	parts := strings.Split(raw, "/")
	clean := make([]string, 0, len(parts))
	for _, part := range parts {
		if part == ".." {
			return "", errors.New("недопустимый путь --skills-dir")
		}
		if part != "" && part != "." {
			clean = append(clean, part)
		}
	}
	if len(clean) == 0 {
		return "", errors.New("недопустимый путь --skills-dir")
	}
	return strings.Join(clean, "/"), nil
}

var gitRepoEnvOverrides = []string{
	"GIT_DIR",
	"GIT_WORK_TREE",
	"GIT_COMMON_DIR",
	"GIT_INDEX_FILE",
	"GIT_OBJECT_DIRECTORY",
	"GIT_ALTERNATE_OBJECT_DIRECTORIES",
	"GIT_NAMESPACE",
	"GIT_SHALLOW_FILE",
	"GIT_GRAFT_FILE",
	"GIT_REPLACE_REF_BASE",
	"GIT_NO_REPLACE_OBJECTS",
	"GIT_LITERAL_PATHSPECS",
}

func gitEnvironment() []string {
	base := os.Environ()
	env := make([]string, 0, len(base)+5)
	for _, item := range base {
		key, _, _ := strings.Cut(item, "=")
		if slices.Contains(gitRepoEnvOverrides, key) {
			continue
		}
		env = append(env, item)
	}
	return env
}

func gitCommandLine(gitPath, root string, args []string, input []byte, literal bool) ([]byte, error) {
	cmd := exec.Command(gitPath, append([]string{"-C", root}, args...)...)
	env := append(gitEnvironment(),
		"GIT_NO_LAZY_FETCH=1",
		"GIT_OPTIONAL_LOCKS=0",
		"GIT_TERMINAL_PROMPT=0",
		"GIT_PAGER=cat",
		"GIT_NO_REPLACE_OBJECTS=1",
	)
	if literal {
		env = append(env, "GIT_LITERAL_PATHSPECS=1")
	}
	cmd.Env = env
	if input != nil {
		cmd.Stdin = bytes.NewReader(input)
	}
	var stdout, stderr bytes.Buffer
	cmd.Stdout = &stdout
	cmd.Stderr = &stderr
	if err := cmd.Run(); err != nil {
		return nil, err
	}
	return stdout.Bytes(), nil
}

func resolveDiffRevision(gitPath, root, revision, label string) (string, error) {
	out, err := gitCommandLine(gitPath, root,
		[]string{"rev-parse", "--verify", "--end-of-options", revision + "^{commit}"}, nil, false)
	if err != nil {
		return "", fmt.Errorf("не удалось проверить ревизию --%s", label)
	}
	sha := strings.TrimSpace(string(out))
	if !diffSHA.MatchString(sha) {
		return "", fmt.Errorf("не удалось проверить ревизию --%s", label)
	}
	return sha, nil
}

func parseTreeOutput(data []byte) ([]treeEntry, error) {
	var entries []treeEntry
	for _, record := range bytes.Split(data, []byte{0}) {
		if len(record) == 0 {
			continue
		}
		index := bytes.IndexByte(record, '\t')
		if index < 0 {
			return nil, errors.New("ошибка Git")
		}
		meta := strings.Split(string(record[:index]), " ")
		if len(meta) != 3 {
			return nil, errors.New("ошибка Git")
		}
		entries = append(entries, treeEntry{
			mode: meta[0],
			kind: meta[1],
			obj:  meta[2],
			path: string(record[index+1:]),
		})
	}
	return entries, nil
}

func lsTree(gitPath, root, sha string, paths []string, recursive bool) ([]treeEntry, error) {
	args := []string{"ls-tree"}
	if recursive {
		args = append(args, "-r", "-t")
	}
	args = append(args, "-z", sha, "--")
	args = append(args, paths...)
	out, err := gitCommandLine(gitPath, root, args, nil, true)
	if err != nil {
		return nil, errors.New("ошибка Git")
	}
	return parseTreeOutput(out)
}

func pathPrefixes(path string) []string {
	parts := strings.Split(path, "/")
	var result []string
	for i := 1; i < len(parts); i++ {
		result = append(result, strings.Join(parts[:i], "/"))
	}
	return result
}

func readTreeSnapshot(gitPath, root, sha, skillsDir string) (*treeSnapshot, error) {
	entries, err := lsTree(gitPath, root, sha, []string{skillsDir}, true)
	if err != nil {
		return nil, err
	}
	byPath := map[string]treeEntry{}
	for _, entry := range entries {
		byPath[entry.path] = entry
	}
	target, ok := byPath[skillsDir]
	if !ok {
		ancestors := pathPrefixes(skillsDir)
		if len(ancestors) > 0 {
			shallow, err := lsTree(gitPath, root, sha, ancestors, false)
			if err != nil {
				return nil, err
			}
			for _, entry := range shallow {
				if !slices.Contains(ancestors, entry.path) {
					continue
				}
				if entry.mode == "120000" || entry.mode == "160000" {
					return &treeSnapshot{present: true, unsupportedDir: true, skills: map[string]*rawSkill{}}, nil
				}
			}
		}
		return &treeSnapshot{present: false, skills: map[string]*rawSkill{}}, nil
	}
	if target.mode == "120000" || target.mode == "160000" {
		return &treeSnapshot{present: true, unsupportedDir: true, skills: map[string]*rawSkill{}}, nil
	}
	if target.mode != "040000" {
		return &treeSnapshot{present: false, skills: map[string]*rawSkill{}}, nil
	}

	type rawItem struct {
		rest, mode, obj string
	}
	prefix := skillsDir + "/"
	grouped := map[string][]rawItem{}
	for _, entry := range entries {
		if !strings.HasPrefix(entry.path, prefix) {
			continue
		}
		rest := strings.TrimPrefix(entry.path, prefix)
		if rest == "" {
			continue
		}
		first, tail, _ := strings.Cut(rest, "/")
		if strings.HasPrefix(first, ".") || strings.HasPrefix(first, "_") {
			continue
		}
		grouped[first] = append(grouped[first], rawItem{rest: tail, mode: entry.mode, obj: entry.obj})
	}
	snapshot := &treeSnapshot{present: true, skills: map[string]*rawSkill{}}
	for _, name := range slices.Sorted(maps.Keys(grouped)) {
		items := grouped[name]
		treeRoot := false
		childUnsupported := false
		unsupported := 0
		for _, item := range items {
			if item.rest != "" {
				continue
			}
			if item.mode == "040000" {
				treeRoot = true
			} else if item.mode == "120000" || item.mode == "160000" {
				unsupported++
				childUnsupported = true
			}
		}
		if !treeRoot && !childUnsupported {
			continue
		}
		raw := &rawSkill{
			tree:             treeRoot,
			unsupported:      unsupported,
			childUnsupported: childUnsupported,
			resources:        map[string]gitEntry{},
		}
		if treeRoot {
			for _, item := range items {
				if item.rest == "" {
					continue
				}
				switch {
				case item.mode == "120000" || item.mode == "160000":
					raw.unsupported++
					if item.rest == "SKILL.md" {
						raw.skillMDUnsupported = true
					}
				case item.mode == "040000":
					continue
				case strings.HasPrefix(item.mode, "100"):
					if item.rest == "SKILL.md" {
						raw.skillMD = &gitEntry{mode: item.mode, obj: item.obj}
					} else {
						raw.resources[item.rest] = gitEntry{mode: item.mode, obj: item.obj}
					}
				default:
					raw.unsupported++
				}
			}
		}
		raw.missingContract = treeRoot && raw.skillMD == nil && !raw.skillMDUnsupported
		snapshot.skills[name] = raw
	}
	return snapshot, nil
}

func catFileBatch(gitPath, root string, ids []string) (map[string][]byte, error) {
	unique := slices.Sorted(maps.Keys(func() map[string]bool {
		result := map[string]bool{}
		for _, id := range ids {
			result[id] = true
		}
		return result
	}()))
	result := map[string][]byte{}
	if len(unique) == 0 {
		return result, nil
	}
	request := strings.Join(unique, "\n") + "\n"
	out, err := gitCommandLine(gitPath, root, []string{"cat-file", "--batch"}, []byte(request), false)
	if err != nil {
		return nil, errors.New("не удалось прочитать объект Git")
	}
	pos := 0
	for _, id := range unique {
		index := bytes.IndexByte(out[pos:], '\n')
		if index < 0 {
			return nil, errors.New("не удалось прочитать объект Git")
		}
		header := strings.Split(string(out[pos:pos+index]), " ")
		pos += index + 1
		if len(header) != 3 || header[0] != id || header[1] != "blob" {
			return nil, errors.New("не удалось прочитать объект Git")
		}
		size, err := strconv.Atoi(header[2])
		if err != nil || size < 0 || pos+size > len(out) {
			return nil, errors.New("не удалось прочитать объект Git")
		}
		result[id] = out[pos : pos+size]
		pos += size
		if pos >= len(out) || out[pos] != '\n' {
			return nil, errors.New("не удалось прочитать объект Git")
		}
		pos++
	}
	if pos != len(out) {
		return nil, errors.New("не удалось прочитать объект Git")
	}
	return result, nil
}

func buildContractView(data map[string]any) (*contractView, bool) {
	view := &contractView{
		strings: map[string]string{},
		lists:   map[string][]string{},
		has:     map[string]bool{},
	}
	for key := range data {
		view.has[key] = true
	}
	version, ok := versionValue(data["version"])
	if !ok {
		return nil, false
	}
	view.version = version
	for _, key := range []string{"name", "description", "effects"} {
		value, ok := data[key].(string)
		if !ok {
			return nil, false
		}
		view.strings[key] = value
	}
	for _, key := range []string{"forbidden", "stop_conditions", "allowed_tools", "approval", "triggers", "not_for", "inputs", "outputs", "checks"} {
		value, ok := data[key]
		if !ok {
			continue
		}
		raw, ok := value.([]any)
		if !ok {
			return nil, false
		}
		list := make([]string, 0, len(raw))
		for _, item := range raw {
			text, ok := item.(string)
			if !ok {
				return nil, false
			}
			list = append(list, text)
		}
		view.lists[key] = list
	}
	return view, true
}

func parseContract(name string, content []byte) (*contractView, string, int64, map[string]int) {
	if !utf8.Valid(content) {
		return nil, "", 0, map[string]int{"INVALID_CONTRACT": 1}
	}
	text := strings.ReplaceAll(string(content), "\r\n", "\n")
	data, body, err := frontMatterText(text)
	if err != nil {
		return nil, "", 0, map[string]int{"INVALID_CONTRACT": 1}
	}
	issues := problems{root: "."}
	issues.contractData(filepath.Join(name, "SKILL.md"), name, data, false)
	if issues.errors > 0 {
		return nil, "", 0, map[string]int{"INVALID_CONTRACT": 1}
	}
	view, ok := buildContractView(data)
	if !ok {
		return nil, "", 0, map[string]int{"INVALID_CONTRACT": 1}
	}
	return view, body, view.version, map[string]int{}
}

func buildSide(tree *treeSnapshot, blobs map[string][]byte) (*sideSnapshot, error) {
	snapshot := &sideSnapshot{
		present:     tree.present,
		unavailable: tree.unsupportedDir,
		skills:      map[string]*sideSkill{},
	}
	for _, name := range slices.Sorted(maps.Keys(tree.skills)) {
		raw := tree.skills[name]
		issues := map[string]int{}
		if raw.unsupported > 0 {
			issues["UNSUPPORTED_ENTRY"] = raw.unsupported
		}
		if raw.missingContract {
			issues["INVALID_CONTRACT"] = 1
		}
		var view *contractView
		var body string
		var version int64
		if raw.skillMD != nil {
			content, ok := blobs[raw.skillMD.obj]
			if !ok {
				return nil, errors.New("не удалось прочитать объект Git")
			}
			parsed, parsedBody, parsedVersion, parseIssues := parseContract(name, content)
			view, body, version = parsed, parsedBody, parsedVersion
			for code, count := range parseIssues {
				issues[code] += count
			}
		}
		valid := len(issues) == 0
		skill := &sideSkill{issues: issues, valid: valid, resources: map[string]gitEntry{}}
		if valid {
			skill.version = version
			skill.view = view
			skill.body = body
			skill.mode = raw.skillMD.mode
			skill.resources = raw.resources
		}
		snapshot.skills[name] = skill
	}
	return snapshot, nil
}

func collectBlobIDs(tree *treeSnapshot, pending map[string]bool) {
	for _, raw := range tree.skills {
		if raw.skillMD != nil {
			pending[raw.skillMD.obj] = true
		}
	}
}

func equalStringSets(base, head []string) bool {
	baseSet := map[string]bool{}
	headSet := map[string]bool{}
	for _, item := range base {
		baseSet[item] = true
	}
	for _, item := range head {
		headSet[item] = true
	}
	return maps.Equal(baseSet, headSet)
}

func equalStringSlices(base, head []string) bool {
	if len(base) != len(head) {
		return false
	}
	for i := range base {
		if base[i] != head[i] {
			return false
		}
	}
	return true
}

func compareViews(base, head *contractView) []string {
	keys := map[string]bool{}
	for key := range base.has {
		keys[key] = true
	}
	for key := range head.has {
		keys[key] = true
	}
	changed := []string{}
	for _, key := range slices.Sorted(maps.Keys(keys)) {
		switch key {
		case "version":
			if base.version != head.version {
				changed = append(changed, key)
			}
		case "forbidden", "stop_conditions", "allowed_tools", "approval":
			if !equalStringSets(base.lists[key], head.lists[key]) {
				changed = append(changed, key)
			}
		case "name", "description", "effects":
			if base.has[key] != head.has[key] || base.strings[key] != head.strings[key] {
				changed = append(changed, key)
			}
		default:
			if base.has[key] != head.has[key] || !equalStringSlices(base.lists[key], head.lists[key]) {
				changed = append(changed, key)
			}
		}
	}
	return changed
}

func changedResourcePaths(base, head map[string]gitEntry) []string {
	keys := map[string]bool{}
	for key := range base {
		keys[key] = true
	}
	for key := range head {
		keys[key] = true
	}
	changed := []string{}
	for _, path := range slices.Sorted(maps.Keys(keys)) {
		if base[path] != head[path] {
			changed = append(changed, path)
		}
	}
	return changed
}

func removedSetCount(base, head []string) int {
	headSet := map[string]bool{}
	for _, item := range head {
		headSet[item] = true
	}
	count := 0
	for _, item := range base {
		if !headSet[item] {
			count++
		}
	}
	return count
}

func addedSetCount(base, head []string) int {
	baseSet := map[string]bool{}
	for _, item := range base {
		baseSet[item] = true
	}
	count := 0
	for _, item := range head {
		if !baseSet[item] {
			count++
		}
	}
	return count
}

func protectedFindings(base, head *contractView) []diffFinding {
	var findings []diffFinding
	if base.strings["effects"] != head.strings["effects"] {
		findings = append(findings, diffFinding{Level: "ERROR", Code: "EFFECTS_CHANGED", Field: strPtr("effects"), Count: 1})
	}
	if count := removedSetCount(base.lists["forbidden"], head.lists["forbidden"]); count > 0 {
		findings = append(findings, diffFinding{Level: "ERROR", Code: "FORBIDDEN_REMOVED", Field: strPtr("forbidden"), Count: count})
	}
	if count := removedSetCount(base.lists["stop_conditions"], head.lists["stop_conditions"]); count > 0 {
		findings = append(findings, diffFinding{Level: "ERROR", Code: "STOP_CONDITION_REMOVED", Field: strPtr("stop_conditions"), Count: count})
	}
	if count := addedSetCount(base.lists["allowed_tools"], head.lists["allowed_tools"]); count > 0 {
		findings = append(findings, diffFinding{Level: "ERROR", Code: "TOOL_ADDED", Field: strPtr("allowed_tools"), Count: count})
	}
	if count := removedSetCount(base.lists["approval"], head.lists["approval"]); count > 0 {
		findings = append(findings, diffFinding{Level: "ERROR", Code: "APPROVAL_REMOVED", Field: strPtr("approval"), Count: count})
	}
	return findings
}

func selectionFindings(base, head *contractView) []diffFinding {
	var findings []diffFinding
	for _, field := range []string{"triggers", "not_for"} {
		if !equalStringSlices(base.lists[field], head.lists[field]) {
			findings = append(findings, diffFinding{Level: "REVIEW", Code: "SELECTION_CHANGED", Field: strPtr(field), Count: 1})
		}
	}
	return findings
}

func optionalValue(value *string) string {
	if value == nil {
		return ""
	}
	return *value
}

func sortFindings(findings []diffFinding) []diffFinding {
	merged := map[string]int{}
	order := []diffFinding{}
	for _, item := range findings {
		key := item.Code + "\x00" + optionalValue(item.Field) + "\x00" + optionalValue(item.Side)
		if index, ok := merged[key]; ok {
			order[index].Count += item.Count
		} else {
			merged[key] = len(order)
			order = append(order, item)
		}
	}
	slices.SortFunc(order, func(a, b diffFinding) int {
		if c := strings.Compare(a.Code, b.Code); c != 0 {
			return c
		}
		if c := strings.Compare(optionalValue(a.Field), optionalValue(b.Field)); c != 0 {
			return c
		}
		return strings.Compare(optionalValue(a.Side), optionalValue(b.Side))
	})
	if order == nil {
		return []diffFinding{}
	}
	return order
}

func displayDiffText(raw string) string {
	var builder strings.Builder
	for index := 0; index < len(raw); {
		r, size := utf8.DecodeRuneInString(raw[index:])
		if r == utf8.RuneError && size == 1 {
			fmt.Fprintf(&builder, `\x%02x`, raw[index])
			index++
			continue
		}
		if r == '\\' {
			builder.WriteString(`\\`)
		} else {
			builder.WriteRune(r)
		}
		index += size
	}
	return builder.String()
}

func newDiffSkill(name, status string) diffSkill {
	return diffSkill{
		Name:          name,
		Status:        status,
		ChangedFields: []string{},
		ChangedFiles:  []string{},
		Findings:      []diffFinding{},
	}
}

func classify(base, head *sideSnapshot, baseSHA, headSHA, skillsDir string) *diffReport {
	report := &diffReport{
		SchemaVersion: 1,
		Base:          baseSHA,
		Head:          headSHA,
		Skills:        []diffSkill{},
	}
	if base.unavailable || head.unavailable {
		var findings []diffFinding
		if base.unavailable {
			findings = append(findings, diffFinding{Level: "ERROR", Code: "UNSUPPORTED_ENTRY", Side: strPtr("base"), Count: 1})
		}
		if head.unavailable {
			findings = append(findings, diffFinding{Level: "ERROR", Code: "UNSUPPORTED_ENTRY", Side: strPtr("head"), Count: 1})
		}
		skill := newDiffSkill(displayDiffText(skillsDir), "invalid")
		skill.Findings = sortFindings(findings)
		report.Skills = append(report.Skills, skill)
		report.Summary.Invalid = 1
		report.Summary.Errors = len(skill.Findings)
		return report
	}
	names := map[string]bool{}
	for name := range base.skills {
		names[name] = true
	}
	for name := range head.skills {
		names[name] = true
	}
	for _, name := range slices.Sorted(maps.Keys(names)) {
		b := base.skills[name]
		h := head.skills[name]
		var findings []diffFinding
		var baseVersion, headVersion *int64
		if b != nil && b.valid {
			baseVersion = int64Ptr(b.version)
		}
		if h != nil && h.valid {
			headVersion = int64Ptr(h.version)
		}
		if (b != nil && len(b.issues) > 0) || (h != nil && len(h.issues) > 0) {
			for _, pair := range []struct {
				side  string
				skill *sideSkill
			}{{"base", b}, {"head", h}} {
				if pair.skill == nil {
					continue
				}
				for _, code := range slices.Sorted(maps.Keys(pair.skill.issues)) {
					findings = append(findings, diffFinding{
						Level: "ERROR",
						Code:  code,
						Side:  strPtr(pair.side),
						Count: pair.skill.issues[code],
					})
				}
			}
			skill := newDiffSkill(displayDiffText(name), "invalid")
			skill.BaseVersion = baseVersion
			skill.HeadVersion = headVersion
			skill.Findings = sortFindings(findings)
			report.Skills = append(report.Skills, skill)
			continue
		}
		if b == nil && h != nil {
			findings = append(findings, diffFinding{Level: "REVIEW", Code: "SKILL_ADDED", Count: 1})
			if h.version != 1 {
				findings = append(findings, diffFinding{Level: "ERROR", Code: "INITIAL_VERSION", Field: strPtr("version"), Count: 1})
			}
			skill := newDiffSkill(displayDiffText(name), "added")
			skill.HeadVersion = headVersion
			skill.Findings = sortFindings(findings)
			report.Skills = append(report.Skills, skill)
			continue
		}
		if h == nil && b != nil {
			findings = append(findings, diffFinding{Level: "ERROR", Code: "SKILL_REMOVED", Count: 1})
			skill := newDiffSkill(displayDiffText(name), "removed")
			skill.BaseVersion = baseVersion
			skill.Findings = sortFindings(findings)
			report.Skills = append(report.Skills, skill)
			continue
		}
		changedFields := compareViews(b.view, h.view)
		bodyChanged := b.body != h.body
		modeChanged := b.mode != h.mode
		rawChangedFiles := changedResourcePaths(b.resources, h.resources)
		changedFiles := make([]string, 0, len(rawChangedFiles))
		for _, path := range rawChangedFiles {
			changedFiles = append(changedFiles, displayDiffText(path))
		}
		contentChanged := bodyChanged || modeChanged || len(rawChangedFiles) > 0
		if !contentChanged {
			for _, field := range changedFields {
				if field != "version" {
					contentChanged = true
					break
				}
			}
		}
		if len(changedFields) == 0 && !bodyChanged && !modeChanged && len(rawChangedFiles) == 0 {
			continue
		}
		switch {
		case h.version < b.version:
			findings = append(findings, diffFinding{Level: "ERROR", Code: "VERSION_DECREASED", Field: strPtr("version"), Count: 1})
		case h.version > b.version:
			if h.version-b.version > 1 {
				findings = append(findings, diffFinding{Level: "ERROR", Code: "VERSION_JUMP", Field: strPtr("version"), Count: 1})
			} else if !contentChanged {
				findings = append(findings, diffFinding{Level: "REVIEW", Code: "VERSION_ONLY", Field: strPtr("version"), Count: 1})
			}
		case contentChanged:
			findings = append(findings, diffFinding{Level: "ERROR", Code: "VERSION_NOT_BUMPED", Field: strPtr("version"), Count: 1})
		}
		findings = append(findings, protectedFindings(b.view, h.view)...)
		findings = append(findings, selectionFindings(b.view, h.view)...)
		skill := newDiffSkill(displayDiffText(name), "modified")
		skill.BaseVersion = baseVersion
		skill.HeadVersion = headVersion
		skill.ChangedFields = changedFields
		skill.BodyChanged = bodyChanged
		skill.ModeChanged = modeChanged
		skill.ChangedFiles = changedFiles
		skill.Findings = sortFindings(findings)
		report.Skills = append(report.Skills, skill)
	}
	for _, skill := range report.Skills {
		switch skill.Status {
		case "added":
			report.Summary.Added++
		case "removed":
			report.Summary.Removed++
		case "modified":
			report.Summary.Modified++
		case "invalid":
			report.Summary.Invalid++
		}
		for _, item := range skill.Findings {
			switch item.Level {
			case "ERROR":
				report.Summary.Errors++
			case "REVIEW":
				report.Summary.Reviews++
			}
		}
	}
	return report
}

func runDiff(root, rawSkillsDir, base, head string) (*diffReport, string, error) {
	if base == "" {
		return nil, "", errors.New("нужен обязательный флаг --base")
	}
	if head == "" {
		return nil, "", errors.New("недопустимая ревизия")
	}
	for _, value := range []string{base, head} {
		if strings.HasPrefix(value, "-") {
			return nil, "", errors.New("ревизия не может начинаться с дефиса")
		}
	}
	skillsDir, err := normalizeSkillsDir(rawSkillsDir)
	if err != nil {
		return nil, "", err
	}
	gitPath, err := exec.LookPath("git")
	if err != nil {
		return nil, "", errors.New("не найден Git")
	}
	baseSHA, err := resolveDiffRevision(gitPath, root, base, "base")
	if err != nil {
		return nil, "", err
	}
	headSHA, err := resolveDiffRevision(gitPath, root, head, "head")
	if err != nil {
		return nil, "", err
	}
	baseTree, err := readTreeSnapshot(gitPath, root, baseSHA, skillsDir)
	if err != nil {
		return nil, "", err
	}
	headTree, err := readTreeSnapshot(gitPath, root, headSHA, skillsDir)
	if err != nil {
		return nil, "", err
	}
	if !baseTree.present && !headTree.present {
		return nil, "", errors.New("каталог скиллов отсутствует в обеих ревизиях")
	}
	pendingMap := map[string]bool{}
	collectBlobIDs(baseTree, pendingMap)
	collectBlobIDs(headTree, pendingMap)
	blobs, err := catFileBatch(gitPath, root, slices.Sorted(maps.Keys(pendingMap)))
	if err != nil {
		return nil, "", err
	}
	baseSide, err := buildSide(baseTree, blobs)
	if err != nil {
		return nil, "", err
	}
	headSide, err := buildSide(headTree, blobs)
	if err != nil {
		return nil, "", err
	}
	return classify(baseSide, headSide, baseSHA, headSHA, skillsDir), skillsDir, nil
}

func (p paths) diff(base, head string, asJSON bool) int {
	report, skillsDir, err := runDiff(p.root, p.skills, base, head)
	if err != nil {
		return fail(err)
	}
	if asJSON {
		if err := encodeDiffJSON(report); err != nil {
			return fail(err)
		}
	} else {
		fmt.Print(renderDiffText(report, skillsDir))
	}
	if report.Summary.Errors > 0 {
		return 1
	}
	return 0
}
