package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"math"
	"os"
	"slices"
	"strconv"
	"strings"
)

type summary struct {
	Version        int64          `json:"version"`
	Runs           int            `json:"runs"`
	Evaluated      int            `json:"evaluated"`
	OK             int            `json:"ok"`
	Rejected       int            `json:"rejected"`
	NeedsData      int            `json:"needs-data"`
	Aborted        int            `json:"aborted"`
	FirstTry       int            `json:"first_try"`
	FirstTryRate   *float64       `json:"first_try_rate"`
	Overrides      int            `json:"overrides"`
	Last           string         `json:"last"`
	RecentOKRate   *float64       `json:"recent_ok_rate"`
	Degrading      bool           `json:"degrading"`
	FailureClasses map[string]int `json:"failure_classes"`
}

type payload struct {
	Journal  string                     `json:"journal"`
	RunKind  string                     `json:"run_kind"`
	Records  int                        `json:"records"`
	Invalid  []issue                    `json:"invalid"`
	Versions map[string]map[int64]summary `json:"versions"`
	Skills   map[string]summary         `json:"skills"`
	Unused   []string                   `json:"unused"`
	Unknown  []string                   `json:"unknown"`
}

// Decimal formatting matches Python round(rate, 3), including halfway values.
func fraction(count, total int) *float64 {
	if total == 0 {
		return nil
	}
	rate := float64(count) / float64(total)
	rounded, _ := strconv.ParseFloat(strconv.FormatFloat(rate, 'f', 3, 64), 64)
	return &rounded
}

func summarize(records []record, window int, threshold float64) summary {
	slices.SortStableFunc(records, func(a, b record) int { return a.when.Compare(b.when) })
	result := summary{Version: records[0].Version, Runs: len(records), Last: records[len(records)-1].when.Format("2006-01-02"), FailureClasses: map[string]int{}}
	var evaluated []bool
	for _, r := range records {
		if r.HumanOverride {
			result.Overrides++
		}
		switch r.Verdict {
		case "ok":
			result.OK++
			if r.Iterations == 1 {
				result.FirstTry++
			}
			evaluated = append(evaluated, true)
		case "rejected":
			result.Rejected++
			result.FailureClasses[*r.FailureClass]++
			evaluated = append(evaluated, false)
		case "needs-data":
			result.NeedsData++
		case "aborted":
			result.Aborted++
		}
	}
	result.Evaluated = len(evaluated)
	result.FirstTryRate = fraction(result.FirstTry, result.Evaluated)
	recent := evaluated[max(0, len(evaluated)-window):]
	ok := 0
	for _, passed := range recent {
		if passed {
			ok++
		}
	}
	result.RecentOKRate = fraction(ok, len(recent))
	result.Degrading = len(recent) == window && float64(ok)/float64(window) < threshold
	return result
}

func (p paths) report(kind string, window int, threshold float64, asJSON bool) int {
	if window < 1 || math.IsNaN(threshold) || threshold < 0 || threshold > 1 {
		return fail("--window должен быть от 1, --threshold от 0 до 1")
	}
	known, err := p.skillNames(true)
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return fail(err)
	}
	rows, issues, err := readJournal(p.journal)
	if err != nil {
		return fail(err)
	}
	out := payload{Journal: p.journal, RunKind: kind, Invalid: issues, Skills: map[string]summary{}, Versions: map[string]map[int64]summary{}, Unused: []string{}, Unknown: []string{}}
	groups := map[string]map[int64][]record{}
	for _, r := range rows {
		if r.RunKind != kind {
			continue
		}
		out.Records++
		if groups[r.Skill] == nil {
			groups[r.Skill] = map[int64][]record{}
		}
		groups[r.Skill][r.Version] = append(groups[r.Skill][r.Version], r)
	}
	for _, name := range slices.Sorted(maps.Keys(groups)) {
		if !known[name] {
			out.Unknown = append(out.Unknown, name)
		}
		out.Versions[name] = map[int64]summary{}
		for version, records := range groups[name] {
			item := summarize(records, window, threshold)
			out.Versions[name][version] = item
			if version > out.Skills[name].Version {
				out.Skills[name] = item
			}
		}
	}
	for _, name := range slices.Sorted(maps.Keys(known)) {
		if groups[name] == nil {
			out.Unused = append(out.Unused, name)
		}
	}
	if asJSON {
		encoder := json.NewEncoder(os.Stdout)
		encoder.SetIndent("", "  ")
		encoder.SetEscapeHTML(false)
		if err := encoder.Encode(out); err != nil {
			return fail(err)
		}
	} else {
		if _, err := os.Stat(p.journal); errors.Is(err, os.ErrNotExist) {
			fmt.Println("Журнал не найден:", p.journal)
		}
		out.print(window)
	}
	if len(issues) > 0 {
		return 1
	}
	return 0
}

func percent(rate *float64) string {
	if rate == nil {
		return "—"
	}
	return fmt.Sprintf("%.0f%%", *rate*100)
}

func (p payload) print(window int) {
	fmt.Printf("Журнал: %s\nТип: %s. Записей: %d, недействительных: %d\n", p.Journal, p.RunKind, p.Records, len(p.Invalid))
	if len(p.Versions) == 0 {
		fmt.Println("Записей для выбранного типа нет.")
	}
	for _, name := range slices.Sorted(maps.Keys(p.Versions)) {
		for _, version := range slices.Sorted(maps.Keys(p.Versions[name])) {
			s := p.Versions[name][version]
			fmt.Printf("%s v%d | прогонов %d | ok %d | отклонено %d | нужны данные %d | прервано %d | с первой попытки %s | решений человека %d | %s\n",
				name, version, s.Runs, s.OK, s.Rejected, s.NeedsData, s.Aborted, percent(s.FirstTryRate), s.Overrides, s.Last)
			if s.Evaluated < window {
				fmt.Printf("  недостаточно данных для оценки (%d/%d)\n", s.Evaluated, window)
			} else if s.Degrading {
				fmt.Printf("  деградирует — за последние %d оценок успех %s\n", window, percent(s.RecentOKRate))
			}
			var reasons []string
			for _, cause := range slices.Sorted(maps.Keys(s.FailureClasses)) {
				reasons = append(reasons, fmt.Sprintf("%s x %d", cause, s.FailureClasses[cause]))
			}
			if len(reasons) > 0 {
				fmt.Println("  причины отклонений — " + strings.Join(reasons, ", "))
			}
		}
	}
	for _, name := range p.Unknown {
		fmt.Printf("- %s: есть в журнале, но нет в каталоге скиллов\n", name)
	}
	for _, name := range p.Unused {
		fmt.Printf("- %s: ни одного прогона выбранного типа\n", name)
	}
	for _, bad := range p.Invalid {
		fmt.Printf("- строка %d: %s\n", bad.Line, bad.Error)
	}
}
