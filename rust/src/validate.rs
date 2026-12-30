use crate::util::{find_python, normalize_lexical, rel};
use regex::Regex;
use serde_yaml::{Mapping, Value};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::OnceLock;
use walkdir::WalkDir;

const REQUIRED: &[&str] = &[
    "name",
    "description",
    "version",
    "effects",
    "allowed_tools",
    "inputs",
    "outputs",
    "stop_conditions",
    "forbidden",
];
const OPTIONAL: &[&str] = &["approval", "checks", "triggers", "not_for"];
const LIST_FIELDS: &[&str] = &["inputs", "outputs", "stop_conditions", "forbidden", "allowed_tools"];
const EFFECTS: &[&str] = &["none", "local", "external"];
const TOOLS: &[(&str, bool)] = &[
    ("read", false),
    ("python", false),
    ("helm-render", false),
    ("git-read", false),
    ("kubectl-read", true),
    ("write", true),
    ("shell", true),
    ("git-write", true),
    ("kubectl-write", true),
    ("network", true),
];
const MAX_NAME: usize = 64;
const MAX_DESCRIPTION: usize = 1024;
const MAX_ITEM: usize = 300;
const LEGACY_HEADER: &str = "| ID | Скилл | Запрос | Ожидание | Источник | Дата | Статус |";
const REGRESS_HEADER: &str =
    "| ID | Скилл | Запрос | Ожидание | Источник | Дата | Статус | Вид | Тест |";
const CASE_KINDS: &[&str] = &["успех", "отказ", "нет данных", "выбор", "контрпример"];
const REGRESS_STATUS: &[&str] = &["активен", "отменён"];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Level {
    Error,
    Warn,
}

#[derive(Debug, Clone)]
pub struct Problem {
    pub level: Level,
    pub path: String,
    pub message: String,
}

#[derive(Default, Debug, Clone)]
pub struct Problems {
    pub items: Vec<Problem>,
}

impl Problems {
    pub fn error(&mut self, path: impl Into<String>, message: impl Into<String>) {
        self.items.push(Problem {
            level: Level::Error,
            path: path.into(),
            message: message.into(),
        });
    }

    pub fn warn(&mut self, path: impl Into<String>, message: impl Into<String>) {
        self.items.push(Problem {
            level: Level::Warn,
            path: path.into(),
            message: message.into(),
        });
    }

    pub fn has_errors(&self) -> bool {
        self.items.iter().any(|item| item.level == Level::Error)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Case {
    pub id: String,
    pub skill: String,
    pub test: String,
    pub kind: Option<String>,
}

fn re(cell: &'static OnceLock<Regex>, pattern: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pattern).expect("regex"))
}

fn name_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    re(&CELL, r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
}

fn id_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    re(&CELL, r"^R-\d{3,}$")
}

fn date_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    re(&CELL, r"^\d{4}-\d{2}-\d{2}$")
}

fn heading_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    re(&CELL, r"(?m)^#{1,6} ")
}

fn link_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    re(&CELL, r"\[[^\]]*\]\(([^)\s]+)\)")
}

fn test_id_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    re(&CELL, r"^test_\w+\.\w+\.test_\w+$")
}

fn placeholder_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    re(&CELL, r"\{\{|\}\}")
}

fn get_field<'a>(map: &'a Mapping, key: &str) -> Option<&'a Value> {
    map.get(Value::String(key.to_string()))
}

fn mapping_keys(map: &Mapping) -> Vec<String> {
    map.iter()
        .map(|(key, _)| match key {
            Value::String(text) => text.clone(),
            other => format!("{other:?}"),
        })
        .collect()
}

/// Разбирает front-matter. Возвращает (словарь, тело) или текст ошибки.
pub fn parse_front_matter(text: &str) -> Result<(Mapping, String), String> {
    let lines: Vec<&str> = text.lines().collect();
    if lines.first().map(|line| line.trim()) != Some("---") {
        return Err("файл должен начинаться со строки ---".into());
    }
    let closing = lines
        .iter()
        .enumerate()
        .skip(1)
        .find(|(_, line)| line.trim_end() == "---")
        .map(|(index, _)| index);
    let Some(index) = closing else {
        return Err("front-matter не закрыт строкой ---".into());
    };
    let raw = lines[1..index].join("\n");
    let body = lines[index + 1..].join("\n");
    let parsed: Result<Value, _> = serde_yaml::from_str(&raw);
    let value = match parsed {
        Ok(value) => value,
        Err(error) => {
            let text = error.to_string().to_lowercase();
            if text.contains("duplicate") || text.contains("повтор") {
                return Err("front-matter содержит повтор ключа или неверное значение YAML".into());
            }
            return Err(format!("front-matter не разбирается как YAML: {error}"));
        }
    };
    match value {
        Value::Mapping(map) => Ok((map, body)),
        _ => Err("front-matter должен быть словарём".into()),
    }
}

fn read_text(path: &Path, root: &Path, problems: &mut Problems) -> Option<String> {
    match fs::read(path) {
        Ok(bytes) => match String::from_utf8(bytes) {
            Ok(text) => Some(text),
            Err(_) => {
                problems.error(rel(root, path), "файл не в UTF-8");
                None
            }
        },
        Err(error) => {
            problems.error(rel(root, path), format!("файл не читается: {error}"));
            None
        }
    }
}

fn check_string_list(map: &Mapping, field: &str, problems: &mut Problems, shown: &str) {
    let Some(value) = get_field(map, field) else {
        return;
    };
    let Some(items) = value.as_sequence() else {
        problems.error(shown, format!("поле {field}: нужен непустой список"));
        return;
    };
    if items.is_empty() {
        problems.error(shown, format!("поле {field}: нужен непустой список"));
        return;
    }
    let mut seen: HashSet<&str> = HashSet::new();
    for item in items {
        let Some(text) = item.as_str() else {
            problems.error(
                shown,
                format!("поле {field}: элементы должны быть непустыми строками"),
            );
            return;
        };
        if text.trim().is_empty() {
            problems.error(
                shown,
                format!("поле {field}: элементы должны быть непустыми строками"),
            );
            return;
        }
        if text.chars().count() > MAX_ITEM {
            problems.error(
                shown,
                format!("поле {field}: элемент длиннее {MAX_ITEM} символов"),
            );
        }
        if !seen.insert(text) {
            problems.error(shown, format!("поле {field}: дубликат «{text}»"));
        }
    }
}

fn has_windows_anchor(name: &str) -> bool {
    let bytes = name.as_bytes();
    if name.starts_with("//") {
        return true;
    }
    bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':'
}

/// Разрешает относительный путь только внутри каталога скилла.
pub fn local_target(skill_dir: &Path, name: &str) -> Option<PathBuf> {
    if name.contains('\\') || has_windows_anchor(name) || Path::new(name).is_absolute() {
        return None;
    }
    let base = skill_dir
        .canonicalize()
        .unwrap_or_else(|_| normalize_lexical(skill_dir));
    let joined = base.join(name);
    let normalized = normalize_lexical(&joined);
    if !normalized.starts_with(&base) {
        return None;
    }
    if let Ok(canonical) = normalized.canonicalize() {
        if !canonical.starts_with(&base) {
            return None;
        }
        return Some(canonical);
    }
    Some(normalized)
}

fn percent_decode(input: &str) -> String {
    fn hex(byte: u8) -> Option<u8> {
        match byte {
            b'0'..=b'9' => Some(byte - b'0'),
            b'a'..=b'f' => Some(byte - b'a' + 10),
            b'A'..=b'F' => Some(byte - b'A' + 10),
            _ => None,
        }
    }
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%' && index + 2 < bytes.len() {
            if let (Some(high), Some(low)) = (hex(bytes[index + 1]), hex(bytes[index + 2])) {
                out.push(high * 16 + low);
                index += 3;
                continue;
            }
        }
        out.push(bytes[index]);
        index += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn python_syntax_error(target: &Path) -> Option<String> {
    if let Err(error) = fs::read_to_string(target) {
        return Some(match error.kind() {
            std::io::ErrorKind::InvalidData => "UnicodeDecodeError".into(),
            _ => "OSError".into(),
        });
    }
    let python = find_python()?;
    let script = "import ast,sys; ast.parse(open(sys.argv[1], encoding='utf-8').read())";
    let output = Command::new(python)
        .arg("-c")
        .arg(script)
        .arg(target)
        .output()
        .ok()?;
    if output.status.success() {
        None
    } else {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let class = ["SyntaxError", "UnicodeDecodeError", "ValueError", "OSError"]
            .into_iter()
            .find(|name| stderr.contains(name))
            .unwrap_or("SyntaxError");
        Some(class.to_string())
    }
}

fn check_contract(map: &Mapping, skill_dir: &Path, root: &Path, problems: &mut Problems, shown: &str) {
    let keys = mapping_keys(map);
    for key in &keys {
        if !REQUIRED.contains(&key.as_str()) && !OPTIONAL.contains(&key.as_str()) {
            problems.error(shown, format!("неизвестное поле контракта: {key}"));
        }
    }
    for key in REQUIRED {
        if get_field(map, key).is_none() {
            problems.error(shown, format!("нет обязательного поля: {key}"));
        }
    }

    if let Some(value) = get_field(map, "name") {
        match value.as_str() {
            None => problems.error(shown, "поле name: нужна строка"),
            Some(name) => {
                if !name_re().is_match(name) || name.chars().count() > MAX_NAME {
                    problems.error(
                        shown,
                        "поле name: допустимы строчные латинские буквы и цифры, разделённые одиночными дефисами, до 64 символов",
                    );
                }
                let dir_name = skill_dir
                    .file_name()
                    .map(|name| name.to_string_lossy().into_owned())
                    .unwrap_or_default();
                if name != dir_name {
                    problems.error(
                        shown,
                        format!("поле name ({name}) не совпадает с именем каталога ({dir_name})"),
                    );
                }
            }
        }
    }

    if let Some(value) = get_field(map, "description") {
        match value.as_str() {
            None => problems.error(shown, "поле description: нужна непустая строка"),
            Some(text) => {
                if text.trim().is_empty() {
                    problems.error(shown, "поле description: нужна непустая строка");
                } else if text.chars().count() > MAX_DESCRIPTION {
                    problems.error(
                        shown,
                        format!("поле description: длиннее {MAX_DESCRIPTION} символов"),
                    );
                } else if text.contains('<') || text.contains('>') {
                    problems.error(shown, "поле description: угловые скобки запрещены");
                }
            }
        }
    }

    if let Some(value) = get_field(map, "version") {
        let valid = value
            .as_i64()
            .map(|number| number >= 1)
            .unwrap_or(false);
        if !valid {
            problems.error(shown, "поле version: нужно целое число не меньше 1");
        }
    }

    let effects = get_field(map, "effects");
    if let Some(value) = effects {
        let ok = value
            .as_str()
            .map(|text| EFFECTS.contains(&text))
            .unwrap_or(false);
        if !ok {
            problems.error(shown, "поле effects: допустимы none, local, external");
        }
    }

    for field in LIST_FIELDS {
        if get_field(map, field).is_some() {
            check_string_list(map, field, problems, shown);
        }
    }
    for field in ["triggers", "not_for"] {
        if get_field(map, field).is_some() {
            check_string_list(map, field, problems, shown);
        }
    }
    let triggers = get_field(map, "triggers").and_then(Value::as_sequence);
    let not_for = get_field(map, "not_for").and_then(Value::as_sequence);
    if let (Some(triggers), Some(not_for)) = (triggers, not_for) {
        let normalize = |text: &str| {
            text.split_whitespace()
                .collect::<Vec<_>>()
                .join(" ")
                .to_lowercase()
        };
        let forbidden: HashSet<String> = not_for
            .iter()
            .filter_map(Value::as_str)
            .map(normalize)
            .collect();
        for item in triggers.iter().filter_map(Value::as_str) {
            if forbidden.contains(&normalize(item)) {
                problems.error(
                    shown,
                    format!("поля triggers и not_for пересекаются: «{item}»"),
                );
                break;
            }
        }
    }

    let mut needs_approval = effects.and_then(Value::as_str) == Some("external");
    if let Some(tools) = get_field(map, "allowed_tools").and_then(Value::as_sequence) {
        for tool in tools.iter().filter_map(Value::as_str) {
            match TOOLS.iter().find(|(name, _)| *name == tool) {
                None => problems.error(
                    shown,
                    format!("поле allowed_tools: неизвестный инструмент «{tool}»"),
                ),
                Some((_, requires)) => {
                    if *requires {
                        needs_approval = true;
                    }
                }
            }
        }
    }

    let approval = get_field(map, "approval");
    let approval_ok = approval
        .and_then(Value::as_sequence)
        .map(|items| !items.is_empty())
        .unwrap_or(false);
    if needs_approval && !approval_ok {
        problems.error(
            shown,
            "поле approval: обязательно для внешних эффектов и инструментов с подтверждением",
        );
    }
    if approval.is_some() {
        check_string_list(map, "approval", problems, shown);
    }

    if let Some(value) = get_field(map, "checks") {
        check_string_list(map, "checks", problems, shown);
        let Some(items) = value.as_sequence() else {
            return;
        };
        for item in items {
            let Some(text) = item.as_str() else {
                continue;
            };
            if text.trim().is_empty() {
                continue;
            }
            let Some(target) = local_target(skill_dir, text) else {
                problems.error(
                    shown,
                    format!("поле checks: путь выходит за каталог скилла: {text}"),
                );
                continue;
            };
            if !target.is_file() {
                problems.error(shown, format!("поле checks: файл не найден: {text}"));
            } else if target.extension().and_then(|ext| ext.to_str()) == Some("py") {
                if let Some(class) = python_syntax_error(&target) {
                    problems.error(rel(root, &target), format!("скрипт не разбирается: {class}"));
                }
            }
        }
    }
}

fn is_hidden_component(path: &Path, base: &Path) -> bool {
    path.strip_prefix(base)
        .map(|relative| {
            relative.components().any(|component| {
                let text = component.as_os_str().to_string_lossy();
                text.starts_with('.') || text == "__pycache__"
            })
        })
        .unwrap_or(false)
}

fn is_symlink(path: &Path) -> bool {
    fs::symlink_metadata(path)
        .map(|meta| meta.file_type().is_symlink())
        .unwrap_or(false)
}

fn check_body(body: &str, skill_dir: &Path, root: &Path, problems: &mut Problems, shown: &str) {
    if body.trim().is_empty() {
        problems.error(shown, "тело файла пустое");
        return;
    }
    if placeholder_re().is_match(body) {
        problems.error(shown, "в теле остались шаблонные метки {{…}}");
    }
    if !heading_re().is_match(body) {
        problems.error(shown, "в теле нет ни одного заголовка");
    }

    let mut linked: HashSet<PathBuf> = HashSet::new();
    for captures in link_re().captures_iter(body) {
        let target = captures.get(1).map(|m| m.as_str()).unwrap_or("");
        if target.starts_with("http://")
            || target.starts_with("https://")
            || target.starts_with("mailto:")
            || target.starts_with('#')
        {
            continue;
        }
        let without_fragment = target.split('#').next().unwrap_or("");
        let clean = percent_decode(without_fragment.split('?').next().unwrap_or(""));
        if clean.is_empty() {
            continue;
        }
        match local_target(skill_dir, &clean) {
            None => problems.error(shown, format!("ссылка выходит за каталог скилла: {target}")),
            Some(local) => {
                if !local.exists() {
                    problems.error(
                        shown,
                        format!("ссылка указывает на несуществующий файл: {target}"),
                    );
                } else {
                    linked.insert(local.canonicalize().unwrap_or(local));
                }
            }
        }
    }

    for folder_name in ["references", "scripts", "assets"] {
        let folder = skill_dir.join(folder_name);
        if is_symlink(&folder) && local_target(skill_dir, folder_name).is_none() {
            problems.error(shown, format!("папка {folder_name} выходит за каталог скилла"));
            continue;
        }
        if !folder.is_dir() {
            continue;
        }
        for entry in WalkDir::new(&folder).follow_links(false).into_iter().flatten() {
            if !entry.file_type().is_file() {
                continue;
            }
            let path = entry.path();
            if is_hidden_component(path, skill_dir) {
                continue;
            }
            let resolved = path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
            if !linked.contains(&resolved) {
                problems.warn(rel(root, path), "ресурс не подключён ссылкой из SKILL.md");
            }
        }
    }
}

fn validate_skill(skill_dir: &Path, root: &Path, problems: &mut Problems) {
    let path = skill_dir.join("SKILL.md");
    if is_symlink(skill_dir) || is_symlink(&path) {
        problems.error(
            skill_dir.to_string_lossy().replace('\\', "/"),
            "каталог скилла и SKILL.md не могут быть симлинками",
        );
        return;
    }
    if !path.is_file() {
        problems.error(rel(root, skill_dir), "нет файла SKILL.md");
        return;
    }
    let Some(text) = read_text(&path, root, problems) else {
        return;
    };
    let shown = rel(root, &path);
    match parse_front_matter(&text) {
        Err(error) => problems.error(shown, error),
        Ok((map, body)) => {
            check_contract(&map, skill_dir, root, problems, &shown);
            check_body(&body, skill_dir, root, problems, &shown);
        }
    }
}

/// Проверяет таблицу регрессий и возвращает скиллы с активными случаями.
pub fn validate_regress(
    path: &Path,
    root: &Path,
    skill_names: &HashSet<String>,
    problems: &mut Problems,
    mut cases: Option<&mut Vec<Case>>,
) -> HashSet<String> {
    let mut active = HashSet::new();
    if !path.is_file() {
        problems.error(rel(root, path), "файл не найден");
        return active;
    }
    let Some(text) = read_text(path, root, problems) else {
        return active;
    };
    let shown = rel(root, path);
    let mut columns: Option<usize> = None;
    let mut kinds: HashMap<String, BTreeSet<String>> = HashMap::new();
    let mut seen_ids: HashMap<String, usize> = HashMap::new();
    for (index, line) in text.lines().enumerate() {
        let number = index + 1;
        let stripped = line.trim();
        if !stripped.starts_with('|') {
            continue;
        }
        if stripped == REGRESS_HEADER || stripped == LEGACY_HEADER {
            if stripped == REGRESS_HEADER {
                columns = Some(9);
            } else {
                columns = Some(7);
                problems.warn(&shown, "устаревшая таблица, добавь колонки Вид и Тест");
            }
            continue;
        }
        if stripped.chars().all(|ch| "|- ".contains(ch)) {
            continue;
        }
        let Some(column_count) = columns else {
            problems.error(
                &shown,
                format!("строка {number}: нет заголовка таблицы перед случаем"),
            );
            continue;
        };
        let without_first = stripped.strip_prefix('|').unwrap_or(stripped);
        let inner = without_first.strip_suffix('|').unwrap_or(without_first);
        let cells: Vec<&str> = inner.split('|').map(str::trim).collect();
        if cells.len() != column_count {
            problems.error(&shown, format!("строка {number}: ожидается {column_count} колонок"));
            continue;
        }
        let case_id = cells[0];
        let skill = cells[1];
        let request = cells[2];
        let expected = cells[3];
        let source = cells[4];
        let date = cells[5];
        let status = cells[6];
        let (kind, test): (Option<&str>, &str) = if column_count == 9 {
            (Some(cells[7]), cells[8])
        } else {
            (None, "вручную")
        };
        if !id_re().is_match(case_id) {
            problems.error(
                &shown,
                format!("строка {number}: идентификатор «{case_id}» не подходит под шаблон R-000"),
            );
            continue;
        }
        if let Some(previous) = seen_ids.get(case_id) {
            problems.error(
                &shown,
                format!(
                    "строка {number}: идентификатор {case_id} уже есть в строке {previous}"
                ),
            );
        }
        seen_ids.insert(case_id.to_string(), number);
        if !REGRESS_STATUS.contains(&status) {
            problems.error(
                &shown,
                format!("строка {number}: статус должен быть «активен» или «отменён»"),
            );
        }
        let date_ok = date_re().is_match(date)
            && !date.starts_with("0000-")
            && chrono::NaiveDate::parse_from_str(date, "%Y-%m-%d").is_ok();
        if !date_ok {
            problems.error(
                &shown,
                format!("строка {number}: нужна календарная дата ГГГГ-ММ-ДД"),
            );
        }
        if request.is_empty() || expected.is_empty() || source.is_empty() {
            problems.error(
                &shown,
                format!("строка {number}: запрос, ожидание и источник не могут быть пустыми"),
            );
        }
        if status == "активен" {
            active.insert(skill.to_string());
            if !skill_names.contains(skill) {
                problems.error(
                    &shown,
                    format!("строка {number}: скилла «{skill}» нет в каталоге скиллов"),
                );
            }
            if column_count == 9 {
                let kind_value = kind.unwrap_or("");
                if !CASE_KINDS.contains(&kind_value) {
                    problems.error(&shown, format!("строка {number}: неизвестный вид случая"));
                }
                if test != "вручную" && !test_id_re().is_match(test) {
                    problems.error(
                        &shown,
                        format!("строка {number}: нужен ID теста unittest или «вручную»"),
                    );
                }
                kinds
                    .entry(skill.to_string())
                    .or_default()
                    .insert(kind_value.to_string());
            }
            if let Some(list) = cases.as_deref_mut() {
                list.push(Case {
                    id: case_id.to_string(),
                    skill: skill.to_string(),
                    test: test.to_string(),
                    kind: kind.map(str::to_string),
                });
            }
        }
    }
    let mut skill_kinds: Vec<(String, BTreeSet<String>)> = kinds.into_iter().collect();
    skill_kinds.sort_by(|a, b| a.0.cmp(&b.0));
    for (skill, present) in skill_kinds {
        let missing: Vec<&str> = CASE_KINDS
            .iter()
            .copied()
            .filter(|kind| !present.contains(*kind))
            .collect();
        if !missing.is_empty() {
            problems.error(
                &shown,
                format!("{skill}: нет активных случаев — {}", missing.join(", ")),
            );
        }
    }
    if columns.is_none() {
        problems.error(&shown, "нет строки заголовка таблицы в точном виде");
    }
    active
}

pub fn skill_dirs(skills_dir: &Path) -> Vec<PathBuf> {
    let Ok(entries) = fs::read_dir(skills_dir) else {
        return Vec::new();
    };
    let mut dirs: Vec<PathBuf> = entries
        .flatten()
        .map(|entry| entry.path())
        .filter(|path| {
            path.is_dir()
                && !path
                    .file_name()
                    .map(|name| name.to_string_lossy().starts_with('.') || name.to_string_lossy().starts_with('_'))
                    .unwrap_or(false)
        })
        .collect();
    dirs.sort();
    dirs
}

/// Запускает валидацию и печатает отчёт. Возвращает код возврата и собранные случаи.
pub fn run_validate(
    root: &Path,
    skills_dir: &Path,
    regress: &Path,
    no_regress: bool,
    strict: bool,
    cases: Option<&mut Vec<Case>>,
) -> (i32, Problems) {
    if !skills_dir.is_dir() {
        println!("ERROR: каталог скиллов не найден: {}", skills_dir.display());
        return (2, Problems::default());
    }
    let dirs = skill_dirs(skills_dir);
    if dirs.is_empty() {
        println!(
            "ERROR: в каталоге {} нет скиллов",
            skills_dir.display()
        );
        return (2, Problems::default());
    }
    let mut problems = Problems::default();
    let names: HashSet<String> = dirs
        .iter()
        .filter_map(|dir| dir.file_name().map(|name| name.to_string_lossy().into_owned()))
        .collect();
    for dir in &dirs {
        validate_skill(dir, root, &mut problems);
    }
    if !no_regress {
        let active = validate_regress(regress, root, &names, &mut problems, cases);
        let mut missing: Vec<&String> = names.difference(&active).collect();
        missing.sort();
        for name in missing {
            problems.warn(
                format!("skills/{name}/SKILL.md"),
                "нет ни одного активного регрессионного случая",
            );
        }
    }
    let errors = problems
        .items
        .iter()
        .filter(|item| item.level == Level::Error)
        .count();
    let warnings = problems
        .items
        .iter()
        .filter(|item| item.level == Level::Warn)
        .count();
    for item in &problems.items {
        let level = match item.level {
            Level::Error => "ERROR",
            Level::Warn => "WARN",
        };
        println!("{level} {}: {}", item.path, item.message);
    }
    println!(
        "Скиллов: {}, ошибок: {errors}, предупреждений: {warnings}",
        dirs.len()
    );
    let code = if errors > 0 || (strict && warnings > 0) { 1 } else { 0 };
    (code, problems)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn front_matter_parses() {
        let (map, body) = parse_front_matter("---\nname: demo\nversion: 2\n---\n# Title\n").unwrap();
        assert_eq!(get_field(&map, "name").unwrap().as_str(), Some("demo"));
        assert_eq!(body.trim(), "# Title");
    }

    #[test]
    fn front_matter_rejects_duplicate_keys() {
        let result = parse_front_matter("---\nname: demo\nname: other\n---\n# Title\n");
        assert!(result.is_err());
        assert!(result.unwrap_err().contains("повтор"));
    }

    #[test]
    fn local_target_blocks_escape() {
        let dir = std::env::temp_dir().join("skill-harness-test-local-target");
        let skill = dir.join("skill");
        fs::create_dir_all(&skill).unwrap();
        fs::write(skill.join("ok.md"), "ok").unwrap();
        assert!(local_target(&skill, "ok.md").is_some());
        assert!(local_target(&skill, "../outside.md").is_none());
        assert!(local_target(&skill, "/etc/passwd").is_none());
        assert!(local_target(&skill, "..\\outside.md").is_none());
        let _ = fs::remove_dir_all(&dir);
    }
}
