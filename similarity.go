package main

import (
	"cmp"
	_ "embed"
	"maps"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"
)

//go:embed tools/trigger_terms.txt
var triggerTerms string

type skillSelection struct {
	triggers, excluded map[string]bool
}

type vocabulary struct {
	aliases, families map[string]string
	actions           map[string]bool
}

func readVocabulary(text string) vocabulary {
	v := vocabulary{map[string]string{}, map[string]string{}, map[string]bool{}}
	for _, row := range strings.Split(text, "\n") {
		fields := strings.Fields(row)
		if len(fields) < 2 || fields[0] == "#" {
			continue
		}
		kind, canonical := fields[0], fields[1]
		switch kind {
		case "family":
			for _, word := range fields[2:] {
				v.families[word] = "@" + canonical
			}
			continue
		case "skip":
			canonical = ""
		case "action":
			v.actions[canonical] = true
		}
		for _, word := range fields[1:] {
			v.aliases[word] = canonical
		}
	}
	return v
}

var vocab = readVocabulary(triggerTerms)

type triggerProfile struct {
	phrase                      string
	terms, actions, identifiers map[string]bool
}

func features(phrase string) triggerProfile {
	p := triggerProfile{
		phrase: phrase, terms: map[string]bool{}, actions: map[string]bool{}, identifiers: map[string]bool{},
	}
	words := strings.FieldsFunc(phrase, func(r rune) bool { return !unicode.IsLetter(r) && !unicode.IsNumber(r) })
	for _, word := range words {
		if alias, ok := vocab.aliases[word]; ok {
			word = alias
		} else if len(word) == utf8.RuneCountInString(word) {
			p.identifiers[word] = true
		}
		if word == "" {
			continue
		}
		p.terms[word] = true
		if group := vocab.families[word]; group != "" {
			p.terms[group] = true
		}
		if vocab.actions[word] {
			p.actions[word] = true
		}
	}
	return p
}

func intersects(a, b map[string]bool) bool {
	for word := range a {
		if b[word] {
			return true
		}
	}
	return false
}

func hasExtra(a, b map[string]bool) bool {
	for word := range a {
		if !b[word] {
			return true
		}
	}
	return false
}

// Sørensen–Dice on canonical terms, with guards for different intents.
func similarity(a, b triggerProfile) int {
	if a.terms["not"] != b.terms["not"] || (len(a.actions) > 0 && len(b.actions) > 0 && !intersects(a.actions, b.actions)) {
		return 0
	}
	// Distinct names on both sides often identify separate services or environments.
	if hasExtra(a.identifiers, b.identifiers) && hasExtra(b.identifiers, a.identifiers) {
		return 0
	}
	common, topic := 0, false
	for word := range a.terms {
		if b.terms[word] {
			common++
			if !vocab.actions[word] && word != "not" && !strings.HasPrefix(word, "@") {
				topic = true
			}
		}
	}
	if common < 2 || !topic {
		return 0
	}
	return 200 * common / (len(a.terms) + len(b.terms))
}

type overlap struct {
	score                      int
	left, right, first, second string
}

func reviewOverlaps(selections map[string]skillSelection) []overlap {
	names := slices.Sorted(maps.Keys(selections))
	profiles := map[string][]triggerProfile{}
	for _, name := range names {
		for _, phrase := range slices.Sorted(maps.Keys(selections[name].triggers)) {
			profiles[name] = append(profiles[name], features(phrase))
		}
	}
	var reviews []overlap
	for i, left := range names {
		for _, right := range names[i+1:] {
			a, b := selections[left], selections[right]
			// Skip pairs already reported as exact conflicts.
			if intersects(a.triggers, b.triggers) {
				continue
			}
			var best overlap
			for _, x := range profiles[left] {
				if b.excluded[x.phrase] {
					continue
				}
				for _, y := range profiles[right] {
					if a.excluded[y.phrase] {
						continue
					}
					if score := similarity(x, y); score > best.score {
						best = overlap{score, left, right, x.phrase, y.phrase}
					}
				}
			}
			if best.score >= 75 {
				reviews = append(reviews, best)
			}
		}
	}
	// Stable ties keep the alphabetical order of skill pairs.
	slices.SortStableFunc(reviews, func(a, b overlap) int { return cmp.Compare(b.score, a.score) })
	return reviews
}
