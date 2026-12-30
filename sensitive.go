package main

import (
	"regexp"
	"strings"
	"unicode"
)

var (
	secretRE     = regexp.MustCompile(`(?i)-----BEGIN [A-Z0-9 ]*PRIVATE\sKEY-----|\b(bearer|basic)\s+[a-z0-9+/_.=-]+|\b[a-z][a-z0-9+.-]*://[^\s/@]+:[^\s/@]+@`)
	emailRE      = regexp.MustCompile(`[\pL\pN_.+-]+@[\pL\pN_-]+\.[\pL\pN_.-]+`)
	blobRE       = regexp.MustCompile(`[a-zA-Z0-9+/=_-]{40,}`)
	credentialRE = regexp.MustCompile(`(?i)(?:парол[а-яё]*|токен[а-яё]*|секрет[а-яё]*|tokens?|passwords?|passwds?|secrets?|api[-_ ]?keys?|authorizations?|private[-_ ]?keys?)["']?\s*([:=])?\s*`)
	asciiToken   = regexp.MustCompile(`^[A-Za-z0-9+/_.@-]+$`)
	safeWords    = map[string]bool{
		"check": true, "ok": true, "yes": true, "no": true, "verify": true, "valid": true,
		"да": true, "нет": true, "есть": true, "ли": true, "действителен": true, "действительна": true, "действительно": true,
	}
)

// Keep these heuristics aligned with tools/runlog.py. Never echo matched text.
func sensitive(text string) bool {
	if secretRE.MatchString(text) || emailRE.MatchString(text) {
		return true
	}
	for _, part := range blobRE.FindAllString(text, -1) {
		if strings.IndexFunc(part, unicode.IsDigit) >= 0 && strings.IndexFunc(part, unicode.IsLower) >= 0 && strings.IndexFunc(part, unicode.IsUpper) >= 0 {
			return true
		}
	}
	for _, m := range credentialRE.FindAllStringSubmatchIndex(text, -1) {
		words := strings.Fields(text[m[1]:])
		if len(words) == 0 {
			continue
		}
		first := words[0]
		if first[0] == '"' || first[0] == '\'' {
			return true
		}
		token := strings.Trim(first, "\"'\x60.,;:!?()[]{}")
		if m[2] >= 0 {
			if text[m[2]] == '=' || !safeWords[strings.ToLower(token)] {
				return true
			}
			continue
		}
		if asciiToken.MatchString(token) && (len(token) >= 8 || strings.ContainsAny(token, "0123456789_+/=@")) {
			return true
		}
	}
	return false
}
