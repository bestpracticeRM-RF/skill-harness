# skill-harness на Rust

Один бинарник `skill-harness` с подкомандами, повторяющими Python-инструменты из `tools/`:

| Команда | Аналог |
|---|---|
| `skill-harness validate` | `tools/validate_skills.py` |
| `skill-harness check` | `tools/check.py` |
| `skill-harness log` | `tools/log_run.py` |
| `skill-harness report` | `tools/runs_report.py` |
| `skill-harness brief` | `tools/revise_brief.py` |

## Сборка и тесты

Нужен Rust stable и системный компоновщик (`cc`/`gcc` на Linux, MSVC на Windows).

```bash
cargo build --release --manifest-path rust/Cargo.toml
cargo test --manifest-path rust/Cargo.toml
```

Статический бинарник для Linux (полезно, если нет системного `gcc`):

```bash
rustup target add x86_64-unknown-linux-musl
cargo build --release --manifest-path rust/Cargo.toml --target x86_64-unknown-linux-musl
```

Для musl-цели можно указать встроенный `rust-lld` из toolchain в `~/.cargo/config.toml`:

```toml
[target.x86_64-unknown-linux-musl]
linker = "/path/to/.rustup/toolchains/stable-x86_64-unknown-linux-gnu/lib/rustlib/x86_64-unknown-linux-gnu/bin/rust-lld"
```

## Запуск

Корень репозитория берётся из `--root`, переменной `SKILL_HARNESS_ROOT` или текущего каталога.

```bash
./rust/target/release/skill-harness validate --root . --strict
./rust/target/release/skill-harness check --root .
./rust/target/release/skill-harness log --root . --skill example-check-image-tag \
  --request "проверь тег у demo-api" --exit-code 1 --verdict ok
./rust/target/release/skill-harness report --root . --journal runs/runs.sample.jsonl --json
./rust/target/release/skill-harness brief --root . --skill example-check-image-tag
```

## Отличия от Python-версии

- Правила контракта, `REGRESS.md`, журнала и отчёта те же; JSON-отчёт `report --json` совпадает с Python-версией.
- `check` запускает тесты из `tests/` через Python (`unittest`): тесты проверяют Python-скрипты скиллов. Интерпретатор ищется в `PYTHON`, затем `python3` / `python`.
- Синтаксис `.py` из `checks` проверяется через Python, если он доступен; без Python эта проверка пропускается.
- Python-версия в `tools/` остаётся без изменений.
