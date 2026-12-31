from pathlib import Path

from harness_cli import ROOT

HEADER_PREFIX = "| ID |"
SEPARATOR_CHARS = set("|- ")


def write_regress_subset(path, skills):
    """Записывает таблицу регрессий только для перечисленных скиллов."""
    names = set(skills)
    lines = []
    for line in (ROOT / "kit" / "REGRESS.md").read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith(HEADER_PREFIX) or (stripped.startswith("|") and set(stripped) <= SEPARATOR_CHARS):
            lines.append(line)
            continue
        if not stripped.startswith("| R-"):
            continue
        cells = [cell.strip() for cell in stripped[1:].removesuffix("|").split("|")]
        if len(cells) > 1 and cells[1] in names:
            lines.append(line)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target
