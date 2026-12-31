"""Local, deterministic review hints for non-identical skill triggers."""
import re
from itertools import combinations, product
from pathlib import Path


def vocabulary():
    aliases, families, actions = {}, {}, set()
    for row in Path(__file__).with_name("trigger_terms.txt").read_text(encoding="utf-8").splitlines():
        row = row.strip()
        if not row or row.startswith("#"):
            continue
        kind, *words = row.split()
        if kind == "family":
            for word in words[1:]:
                families[word] = "@" + words[0]
        else:
            for word in words:
                aliases[word] = "" if kind == "skip" else words[0]
            if kind == "action":
                actions.add(words[0])
    return aliases, families, actions


ALIASES, FAMILIES, ACTIONS = vocabulary()


def features(phrase):
    words = re.findall(r"[^\W_]+", phrase)
    identifiers = {word for word in words if word.isascii() and word not in ALIASES}
    terms = {ALIASES.get(word, word) for word in words}
    terms.discard("")
    terms.update({FAMILIES[word] for word in terms if word in FAMILIES})
    return terms, terms & ACTIONS, identifiers


def similarity(left, right):
    """Sørensen–Dice on canonical terms, with guards for different intents."""
    a, verbs_a, ids_a = left
    b, verbs_b, ids_b = right
    if ("not" in a) != ("not" in b) or (verbs_a and verbs_b and verbs_a.isdisjoint(verbs_b)):
        return 0
    # Distinct names on both sides often identify separate services or environments.
    if not ids_a.issubset(ids_b) and not ids_b.issubset(ids_a):
        return 0
    shared = a & b
    if len(shared) < 2 or not any(
        word not in ACTIONS and word != "not" and not word.startswith("@") for word in shared
    ):
        return 0
    return 200 * len(shared) // (len(a) + len(b))


def review_overlaps(selections):
    profiles = {
        name: {phrase: features(phrase) for phrase in sorted(fields["triggers"])}
        for name, fields in selections.items()
    }
    reviews = []
    for left, right in combinations(sorted(profiles), 2):
        a, b = selections[left], selections[right]
        if a["triggers"] & b["triggers"]:
            continue  # Already reported as an exact conflict.
        best, first, second = 0, "", ""
        for x, y in product(profiles[left], profiles[right]):
            if x in b["not_for"] or y in a["not_for"]:
                continue
            score = similarity(profiles[left][x], profiles[right][y])
            if score > best:
                best, first, second = score, x, y
        if best >= 75:
            reviews.append((-best, left, right, first, second))
    for negative_score, left, right, first, second in sorted(reviews):
        yield f"похожие триггеры ({-negative_score}%) — {left} «{first}», {right} «{second}»"
