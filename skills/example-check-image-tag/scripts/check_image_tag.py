#!/usr/bin/env python3
"""Проверка явного тега образа в локальном рендере Kubernetes-манифеста.

Читает YAML-документы из стандартного ввода и печатает ровно одну строку результата.
Имена репозиториев, полный YAML и значения Secret не печатаются.

Коды возврата:
  0 — у всех целевых контейнеров явный тег или дайджест;
  1 — найдено нарушение;
  2 — вывод сделать нельзя.
"""
import argparse
import re
import sys

import yaml

WORKLOAD_KINDS = ("Deployment", "StatefulSet", "DaemonSet")
DIGEST_RE = re.compile(r"(?:sha256:[0-9a-f]{64}|sha384:[0-9a-f]{96}|sha512:[0-9a-f]{128})")
NAME_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
TAG_RE = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}")
DEFAULT_FORBIDDEN = ("latest",)


class UniqueKeys(yaml.SafeLoader):
    """Загрузчик, который отклоняет повторяющиеся ключи."""


def _mapping(loader, node, deep=False):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if not isinstance(key, str) or key in result:
            raise ValueError("ambiguous YAML keys")
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


UniqueKeys.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def unknown(reason):
    print("UNKNOWN", reason)
    return 2


class CheckParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(unknown("invalid input parameters"))


def split_image(image):
    """Возвращает (tag, digest). tag равен None, если тег не задан."""
    ref = image.strip()
    digest = None
    if "@" in ref:
        parts = ref.split("@")
        if len(parts) != 2:
            return None, "invalid"
        ref, digest = parts
        if not DIGEST_RE.fullmatch(digest):
            return None, "invalid"
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        tag = last.rsplit(":", 1)[1]
        return (tag or None), digest
    return None, digest


def pod_containers(doc):
    """Возвращает список (поле, контейнер) или None, если структура неверна."""
    spec = doc.get("spec")
    template = spec.get("template") if isinstance(spec, dict) else None
    pod = template.get("spec") if isinstance(template, dict) else None
    if not isinstance(pod, dict):
        return None
    if not isinstance(pod.get("containers"), list) or not pod["containers"]:
        return None
    result = []
    seen = set()
    for field in ("initContainers", "containers"):
        items = pod.get(field, [])
        if items is None:
            continue
        if not isinstance(items, list):
            return None
        for item in items:
            if not isinstance(item, dict):
                return None
            name = item.get("name")
            if not isinstance(name, str) or not NAME_RE.fullmatch(name) or name in seen:
                return None
            seen.add(name)
            result.append((field, item))
    return result


def check(args):
    found = 0
    problems = []
    for doc in yaml.load_all(sys.stdin, Loader=UniqueKeys):
        if doc is None:
            continue
        if not isinstance(doc, dict) or not isinstance(doc.get("kind"), str):
            return unknown("unsupported document")
        kind = doc["kind"]
        if kind.endswith("List"):
            return unknown("List is not supported")
        if kind not in WORKLOAD_KINDS:
            continue
        meta = doc.get("metadata")
        if not isinstance(meta, dict):
            return unknown("invalid metadata")
        namespace = meta.get("namespace", args.namespace)
        if not isinstance(namespace, str) or not namespace:
            return unknown("invalid namespace")
        if namespace != args.namespace or meta.get("name") != args.workload:
            continue
        found += 1
        if found > 1:
            return unknown("workload встречается несколько раз")
        containers = pod_containers(doc)
        if containers is None:
            return unknown("invalid pod spec")
        if not containers:
            return unknown("в поде нет контейнеров")
        selected = containers
        if args.container:
            selected = [pair for pair in containers if pair[1]["name"] == args.container]
            if not selected:
                return unknown("контейнер не найден")
        for _, container in selected:
            image = container.get("image")
            if not isinstance(image, str) or not image.strip():
                return unknown("у контейнера нет строки image")
            ref = image.partition("@")[0]
            last = ref.rsplit("/", 1)[-1]
            if (not last or last.startswith(":") or last.count(":") > 1
                    or any(char.isspace() for char in image)):
                return unknown("некорректная ссылка на образ")
            tag, digest = split_image(image)
            if digest == "invalid":
                return unknown("некорректный дайджест образа")
            if last.endswith(":") or (tag is not None and not TAG_RE.fullmatch(tag)):
                return unknown("некорректный тег образа")
            if digest:
                continue
            if tag is None:
                problems.append(f"{container['name']}: тег не задан")
            elif tag in args.forbidden:
                problems.append(f"{container['name']}: тег {tag}")
    if found == 0:
        return unknown("объект не найден")
    if problems:
        print("DIFF", "; ".join(problems))
        return 1
    print("OK", "явный тег или дайджест у всех целевых контейнеров")
    return 0


def main():
    parser = CheckParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--workload", required=True)
    parser.add_argument("--container")
    parser.add_argument(
        "--forbidden",
        action="append",
        dest="forbidden",
        help="тег, который считается нарушением; можно повторять. По умолчанию latest",
    )
    args = parser.parse_args()
    if not args.namespace.strip() or not args.workload.strip():
        return unknown("invalid input parameters")
    if args.container is not None and not args.container.strip():
        return unknown("invalid input parameters")
    if not args.forbidden:
        args.forbidden = list(DEFAULT_FORBIDDEN)
    try:
        return check(args)
    except (yaml.YAMLError, ValueError, TypeError, RecursionError, OverflowError):
        return unknown("invalid or ambiguous YAML")


if __name__ == "__main__":
    sys.exit(main())
