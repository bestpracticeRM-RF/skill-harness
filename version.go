package main

const maxSkillVersion int64 = 9223372036854775807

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
