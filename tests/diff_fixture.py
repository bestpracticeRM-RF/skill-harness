"""Временные Git-репозитории и синтетические контракты для проверок diff."""
import json
import os
from pathlib import Path
import shutil
import subprocess

HAVE_GIT = shutil.which("git") is not None


def git_env():
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY"):
        env.pop(key, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    return env


def run_git(root, *args, check=True):
    proc = subprocess.run(
        ["git", *args],
        cwd=str(root),
        env=git_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
    )
    if check and proc.returncode != 0:
        raise AssertionError(proc.stderr.decode("utf-8", "replace"))
    return proc


class GitRepo:
    def __init__(self, root, init=True):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        if init:
            run_git(self.root, "init", "-q")
            run_git(self.root, "config", "user.name", "Тест")
            run_git(self.root, "config", "user.email", "test@example.invalid")
            run_git(self.root, "config", "commit.gpgsign", "false")

    def write(self, rel, content, mode=None):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_bytes(content.encode("utf-8"))
        if mode is not None:
            path.chmod(mode)
        return path

    def remove(self, rel):
        path = self.root / rel
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()

    def raw_path(self, raw_rel):
        return os.path.join(os.fsencode(self.root), raw_rel)

    def write_raw(self, raw_rel, content):
        path = self.raw_path(raw_rel)
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(content)
        return path

    def remove_raw(self, raw_rel):
        os.unlink(self.raw_path(raw_rel))

    def symlink(self, rel, target):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path)

    def commit(self, message="change", *, add_all=True, allow_empty=False):
        if add_all:
            run_git(self.root, "add", "-A")
        args = ["commit", "-q", "-m", message]
        if allow_empty:
            args.append("--allow-empty")
        run_git(self.root, *args)
        return self.head()

    def stage_gitlink(self, rel, sha):
        run_git(self.root, "update-index", "--add", "--cacheinfo", f"160000,{sha},{rel}")

    def commit_staged(self, message="gitlink"):
        run_git(self.root, "commit", "-q", "-m", message)
        return self.head()

    def head(self):
        return run_git(self.root, "rev-parse", "HEAD").stdout.decode().strip()

    def branch(self):
        return run_git(self.root, "rev-parse", "--abbrev-ref", "HEAD").stdout.decode().strip()

    def tag(self, name):
        run_git(self.root, "tag", name)

    def status(self):
        return run_git(self.root, "status", "--porcelain=v1", "--untracked-files=all").stdout

    def staged(self):
        return run_git(self.root, "diff", "--cached").stdout

    def unstaged(self):
        return run_git(self.root, "diff").stdout


def yaml_list(key, values):
    lines = [f"{key}:"]
    lines.extend(f"  - {json.dumps(value, ensure_ascii=False)}" for value in values)
    return "\n".join(lines)


def make_skill(
    name,
    version=1,
    *,
    description=None,
    effects="none",
    allowed_tools=("read",),
    inputs=("Вход",),
    outputs=("Выход",),
    stop_conditions=("Остановиться при ошибке",),
    forbidden=("Обращение к кластеру",),
    approval=None,
    checks=None,
    triggers=None,
    not_for=None,
    body="# Скилл\n\nКороткое описание.\n",
    newline="\n",
):
    triggers = list(triggers) if triggers is not None else [f"проверь {name}"]
    not_for = list(not_for) if not_for is not None else [f"удали {name}"]
    description = description if description is not None else f"Проверка {name}"
    lines = [
        "---",
        f"name: {name}",
        f"description: {json.dumps(description, ensure_ascii=False)}",
        f"version: {version}",
        f"effects: {effects}",
        yaml_list("allowed_tools", allowed_tools),
        yaml_list("inputs", inputs),
        yaml_list("outputs", outputs),
        yaml_list("stop_conditions", stop_conditions),
        yaml_list("forbidden", forbidden),
    ]
    if approval is not None:
        lines.append(yaml_list("approval", approval))
    if checks is not None:
        lines.append(yaml_list("checks", checks))
    lines.append(yaml_list("triggers", triggers))
    lines.append(yaml_list("not_for", not_for))
    lines.append("---")
    text = "\n".join(lines) + "\n" + body
    if newline != "\n":
        text = text.replace("\n", newline)
    return text


def write_skill(repo, name, text=None, **kwargs):
    return repo.write(f"skills/{name}/SKILL.md", text if text is not None else make_skill(name, **kwargs))
