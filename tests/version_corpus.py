"""Детерминированный корпус записей YAML для поля version (0.4.1).

Модуль не использует сеть, случайность и внешние зависимости. Ожидаемые
значения вычисляются независимо от CLI по правилам PyYAML SafeLoader.
"""
import re

MAX_VERSION = 9223372036854775807

# Стабильные наборы десятичных цифр Unicode категории Nd.
DIGIT_SETS = (
    ("ascii", "0123456789"),
    ("fullwidth", "０１２３４５６７８９"),
    ("arabic", "٠١٢٣٤٥٦٧٨٩"),
    ("devanagari", "०१२३४५६७८९"),
    ("bengali", "০১২৩৪৫৬৭৮৯"),
)

YAML_INT_RE = re.compile(
    r"""^(?:[-+]?0b[0-1_]+
      |[-+]?0[0-7_]+
      |[-+]?(?:0|[1-9][0-9_]*)
      |[-+]?0x[0-9a-fA-F_]+
      |[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+)$""",
    re.X,
)


def translate(ascii_text, digits):
    return "".join(
        digits[int(char)] if char.isdigit() else char for char in ascii_text
    )


def expected_yaml_int(raw):
    """Повторяет SafeConstructor.construct_yaml_int из PyYAML."""
    value = raw.replace("_", "")
    if not value:
        return None
    sign = 1
    if value[0] == "-":
        sign = -1
    if value[0] in "+-":
        value = value[1:]
    if value == "":
        return None
    try:
        if value == "0":
            return 0
        if value.startswith("0b"):
            return sign * int(value[2:], 2)
        if value.startswith("0x"):
            return sign * int(value[2:], 16)
        if value[0] == "0":
            return sign * int(value, 8)
        if ":" in value:
            parts = value.split(":", 1000)
            if len(parts) > 1000:
                return None
            total = 0
            base = 1
            for part in reversed(parts):
                total += int(part) * base
                base *= 60
            return sign * total
        return sign * int(value)
    except (ValueError, IndexError, TypeError):
        return None


def _expected_version(parsed_value):
    if isinstance(parsed_value, int) and not isinstance(parsed_value, bool):
        if 1 <= parsed_value <= MAX_VERSION:
            return parsed_value
    return None


def build_cases():
    cases = []
    seen = set()

    def add(literal, parsed_value):
        if literal in seen:
            return
        seen.add(literal)
        cases.append({
            "literal": literal,
            "expected_version": _expected_version(parsed_value),
        })

    def add_explicit(content, quote='"'):
        if quote == '"':
            literal = f'!!int "{content}"'
        elif quote == "'":
            literal = f"!!int '{content}'"
        else:
            literal = f"!!int {content}"
        add(literal, expected_yaml_int(content))

    # Явный !!int: разные системы цифр, знаки, пробелы, разделители.
    for _name, digits in DIGIT_SETS:
        for number in range(1, 71):
            raw = translate(str(number), digits)
            add_explicit(raw)
            add_explicit(" " + raw + " ")
            add_explicit("+" + raw)
            add_explicit("-" + raw)
            underscored = raw[0] + "_" + raw[1:] if len(raw) > 1 else raw + "_"
            add_explicit(underscored)
            if number <= 10:
                add_explicit(raw, quote="'")
                add_explicit(" " + raw + " ", quote="'")

    # Смешанные записи цифр из разных наборов.
    for number in range(1, 41):
        ascii_text = str(number)
        for left in range(len(DIGIT_SETS)):
            for right in range(left + 1, len(DIGIT_SETS)):
                mixed = "".join(
                    DIGIT_SETS[left if index % 2 == 0 else right][1][int(char)]
                    for index, char in enumerate(ascii_text)
                )
                add_explicit(mixed)

    # Восьмеричные, шестнадцатеричные и двоичные формы.
    for _name, digits in DIGIT_SETS:
        for number in range(1, 33):
            octal = format(number, "o")
            for prefix in ("0", "0o", "0O"):
                add_explicit(prefix + translate(octal, digits))
            binary = format(number, "b")
            add_explicit("0b" + translate(binary, digits))
            add_explicit("0B" + translate(binary, digits))
            hex_value = format(number, "x")
            translated_hex = "".join(
                digits[int(char)] if char.isdigit() else char for char in hex_value
            )
            add_explicit("0x" + translated_hex)
            add_explicit("0X" + translated_hex.upper())

    # Шестидесятеричные формы и границы.
    for first in range(1, 8):
        for second in range(0, 60, 7):
            add_explicit(f"{first}:{second:02d}")
        for _name, digits in DIGIT_SETS:
            add_explicit(translate(f"{first}:01", digits))
    for content in (
        "1:01", "1:59", "1:00:01", " 1 : 01 ",
        "153722867280912930:07", "153722867280912930:08",
        "307445734561825860:18", "1:60", "1:-1", "1:+1",
    ):
        add_explicit(content)
        for _name, digits in DIGIT_SETS:
            translated = translate(content, digits)
            add_explicit(translated)

    # Границы диапазона, в том числе полноширинными цифрами.
    fullwidth = DIGIT_SETS[1][1]
    for number in (1, 2, MAX_VERSION - 1, MAX_VERSION, MAX_VERSION + 1):
        for _name, digits in DIGIT_SETS:
            add_explicit(translate(str(number), digits))
    for content in (
        "", " ", "   ", "+", "-", "+++2", "++2", "--2", "0o+2", "0o 2",
        "0o-2", "0o", "0b", "0x", "0b2", "0xG", "0o8", "0o ２", "0o+２",
        "0o２", "0１０", "0o２", "０１０", "①", "²", "Ⅳ", "Ⅻ", "一",
        "1.0", "1e2", "true", "null", "1::2", ":1", "1:",
        " 0o2", " 0x10", " 0b10",
    ):
        add_explicit(content)
    add_explicit(translate(str(MAX_VERSION), fullwidth))
    add_explicit(translate(str(MAX_VERSION + 1), fullwidth))

    # Простые (неявные) формы YAML без явного тега.
    for number in range(1, 101):
        add(str(number), expected_yaml_int(str(number)))
    for literal in (
        "1:01", "010", "0x10", "0b10", "1_000", "+12", "-12",
        "153722867280912930:07",
    ):
        if YAML_INT_RE.fullmatch(literal):
            add(literal, expected_yaml_int(literal))
        else:
            add(literal, None)
    for literal in (
        "153722867280912930:08", "307445734561825860:18",
        "２", "٢", "२", "0o2", '"２"', "'２'", '!!str "２"',
        "true", "false", "yes", "on", "null", "~", "2.0", ".inf",
        "2020-01-01", "+++2", "0o+2", "0o 2", "²", "Ⅳ",
        "9223372036854775808", "０１０",
    ):
        add(literal, None)

    # Опорные обязательные примеры таблицы 0.4.1.
    reference = [
        ('!!int "２"', 2),
        ('!!int "٢"', 2),
        ('!!int "२"', 2),
        ('!!int " +２ "', 2),
        ('!!int "१२"', 12),
        ('!!int "２_３"', 23),
        ('!!int "２:０１"', 121),
        ('!!int "０１０"', 10),
        ('!!int "0１０"', 8),
        ('!!int "0o２"', 2),
        ("２", None),
        ('"２"', None),
        ('!!str "２"', None),
        ("0o2", None),
        ('!!int "²"', None),
        ('!!int "Ⅳ"', None),
        ('!!int "0o+2"', None),
        ('!!int "0o 2"', None),
        ('!!int "+++2"', None),
        ("1:01", 61),
        ("153722867280912930:07", MAX_VERSION),
        ("153722867280912930:08", None),
        ("307445734561825860:18", None),
        ("true", None),
        ("2.0", None),
        ("0", None),
        ("-1", None),
    ]
    for literal, expected in reference:
        if literal in seen:
            index = next(i for i, case in enumerate(cases) if case["literal"] == literal)
            cases[index]["expected_version"] = expected
        else:
            seen.add(literal)
            cases.append({"literal": literal, "expected_version": expected})

    return cases


def expected_outcome(version):
    """Ожидаемый статус и находки одного скилла в diff из base v1."""
    if version is None:
        return {
            "status": "invalid",
            "head_version": None,
            "findings": [("ERROR", "INVALID_CONTRACT", None, "head", 1)],
        }
    if version == 1:
        return {
            "status": "modified",
            "head_version": 1,
            "findings": [("ERROR", "VERSION_NOT_BUMPED", "version", None, 1)],
        }
    if version == 2:
        return {
            "status": "modified",
            "head_version": 2,
            "findings": [],
        }
    return {
        "status": "modified",
        "head_version": version,
        "findings": [("ERROR", "VERSION_JUMP", "version", None, 1)],
    }
