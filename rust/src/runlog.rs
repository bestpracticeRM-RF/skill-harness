use chrono::{DateTime, NaiveDateTime, SecondsFormat};
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::Path;
use std::sync::OnceLock;

pub const VERDICTS: &[&str] = &["ok", "rejected", "needs-data", "aborted"];
pub const RUN_KINDS: &[&str] = &["real", "regression", "consistency"];
pub const FAILURE_CLASSES: &[&str] = &[
    "skill",
    "selection",
    "executor",
    "spec",
    "environment",
    "reviewer",
    "human",
    "unknown",
];
pub const FIELDS: &[&str] = &[
    "ts",
    "skill",
    "version",
    "request",
    "branch",
    "exit_code",
    "verdict",
    "reviewer",
    "iterations",
    "human_override",
    "notes",
    "run_kind",
    "failure_class",
];

const SAFE_VALUES: &[&str] = &[
    "check",
    "ok",
    "yes",
    "no",
    "verify",
    "valid",
    "да",
    "нет",
    "есть",
    "ли",
    "действителен",
    "действительна",
    "действительно",
];

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Record {
    pub ts: String,
    pub skill: String,
    pub version: i64,
    pub request: String,
    pub branch: Option<String>,
    pub exit_code: Option<i64>,
    pub verdict: String,
    pub run_kind: String,
    pub failure_class: Option<String>,
    pub reviewer: Option<String>,
    pub iterations: i64,
    pub human_override: bool,
    pub notes: Option<String>,
}

fn secret_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    CELL.get_or_init(|| {
        Regex::new(r"(?i)-----BEGIN [A-Z0-9 ]*PRIVATE\sKEY-----|\b(?:bearer|basic)\s+[a-z0-9+/_.=-]+|\b[a-z][a-z0-9+.-]*://[^\s/@]+:[^\s/@]+@")
            .expect("secret regex")
    })
}

fn credential_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    CELL.get_or_init(|| {
        Regex::new(r#"(?i)(?:парол[а-яё]*|токен[а-яё]*|секрет[а-яё]*|tokens?|passwords?|passwds?|secrets?|api[-_ ]?keys?|authorizations?|private[-_ ]?keys?)["']?\s*(?P<sep>[:=])?\s*"#)
            .expect("credential regex")
    })
}

fn ascii_token_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    CELL.get_or_init(|| Regex::new(r"^[A-Za-z0-9+/_.@-]+$").expect("token regex"))
}

fn email_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    CELL.get_or_init(|| Regex::new(r"[\w.+-]+@[\w-]+\.[\w.-]+").expect("email regex"))
}

fn blob_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    CELL.get_or_init(|| Regex::new(r"[A-Za-z0-9+/=_-]{40,}").expect("blob regex"))
}

fn skill_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    CELL.get_or_init(|| Regex::new(r"^[a-z0-9]+(?:-[a-z0-9]+)*$").expect("skill regex"))
}

/// Ищет секрет после ключевого слова, не отклоняя обычные фразы после двоеточия.
pub fn has_credential_value(value: &str) -> bool {
    let trim_chars: &[char] = &['"', '\'', '`', '.', ',', ';', ':', '!', '?', '(', ')', '[', ']', '{', '}'];
    for captures in credential_re().captures_iter(value) {
        let whole = captures.get(0).expect("whole match");
        let sep = captures.name("sep").map(|m| m.as_str());
        let rest = &value[whole.end()..];
        if rest.is_empty() {
            continue;
        }
        let first = rest.chars().next().unwrap_or('\0');
        if sep == Some(":") || sep == Some("=") {
            if first == '"' || first == '\'' {
                return true;
            }
            let words: Vec<&str> = rest.split_whitespace().collect();
            if words.len() > 1 {
                continue;
            }
            let token = words[0].trim_matches(trim_chars);
            if !token.is_empty() && !SAFE_VALUES.contains(&token.to_lowercase().as_str()) {
                return true;
            }
            continue;
        }
        if first == '"' || first == '\'' {
            return true;
        }
        let token = rest
            .split_whitespace()
            .next()
            .unwrap_or("")
            .trim_matches(trim_chars);
        if token.is_empty() || !ascii_token_re().is_match(token) {
            continue;
        }
        if token.len() >= 8
            || token.chars().any(|ch| ch.is_ascii_digit())
            || token.chars().any(|ch| "_+/=@".contains(ch))
        {
            return true;
        }
    }
    false
}

pub fn looks_like_blob(value: &str) -> bool {
    for found in blob_re().find_iter(value) {
        let chunk = found.as_str();
        let has_digit = chunk.chars().any(|ch| ch.is_ascii_digit());
        let has_upper = chunk.chars().any(|ch| ch.is_ascii_uppercase());
        let has_lower = chunk.chars().any(|ch| ch.is_ascii_lowercase());
        if has_digit && has_upper && has_lower {
            return true;
        }
    }
    false
}

pub fn check_text(name: &str, value: Option<&Value>, required: bool) -> Result<Option<String>, String> {
    let Some(value) = value else {
        if required {
            return Err(format!("поле {name} обязательно"));
        }
        return Ok(None);
    };
    if value.is_null() {
        if required {
            return Err(format!("поле {name} обязательно"));
        }
        return Ok(None);
    }
    let Some(text) = value.as_str() else {
        return Err(format!("поле {name}: нужна непустая строка"));
    };
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return Err(format!("поле {name}: нужна непустая строка"));
    }
    let limit = match name {
        "skill" => Some(64),
        "request" => Some(300),
        "branch" => Some(100),
        "reviewer" => Some(100),
        "notes" => Some(500),
        _ => None,
    };
    if let Some(limit) = limit {
        if trimmed.chars().count() > limit {
            return Err(format!("поле {name}: длиннее {limit} символов"));
        }
    }
    if secret_re().is_match(trimmed)
        || has_credential_value(trimmed)
        || email_re().is_match(trimmed)
        || looks_like_blob(trimmed)
    {
        return Err(format!(
            "поле {name}: похоже на секрет или персональные данные, запись отклонена. Переформулируй без значений и названий секретов и адресов"
        ));
    }
    Ok(Some(trimmed.to_string()))
}

pub fn check_timestamp(value: Option<&Value>) -> Result<String, String> {
    let Some(Value::String(text)) = value else {
        return Err("поле ts обязательно".into());
    };
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return Err("поле ts обязательно".into());
    }
    let normalized = if let Some(without_z) = trimmed.strip_suffix('Z') {
        format!("{without_z}+00:00")
    } else {
        trimmed.to_string()
    };
    let parsed = DateTime::parse_from_rfc3339(&normalized).ok().or_else(|| {
        if let Some((date, time)) = normalized.split_once(' ') {
            DateTime::parse_from_rfc3339(&format!("{date}T{time}")).ok()
        } else {
            None
        }
    });
    match parsed {
        Some(datetime) => Ok(datetime.to_rfc3339_opts(SecondsFormat::AutoSi, false)),
        None => {
            let naive_formats = [
                "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M:%S%.f",
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M:%S%.f",
            ];
            if naive_formats
                .iter()
                .any(|format| NaiveDateTime::parse_from_str(trimmed, format).is_ok())
            {
                Err("поле ts: нужен часовой пояс".into())
            } else {
                Err("поле ts: нужен формат ISO 8601, например 2026-12-27T10:15:00+03:00".into())
            }
        }
    }
}

pub fn validate_record(value: &Value) -> Result<Record, String> {
    let Some(object) = value.as_object() else {
        return Err("запись должна быть объектом JSON".into());
    };
    let known: HashSet<&str> = FIELDS.iter().copied().collect();
    if object.keys().any(|key| !known.contains(key.as_str())) {
        return Err("неизвестные поля записи".into());
    }

    let ts = check_timestamp(object.get("ts"))?;
    let skill = check_text("skill", object.get("skill"), true)?.unwrap_or_default();
    if !skill_re().is_match(&skill) {
        return Err("поле skill: требуется имя скилла без пути".into());
    }

    let version = match object.get("version") {
        Some(Value::Number(number)) => number.as_i64(),
        _ => None,
    }
    .filter(|number| *number >= 1)
    .ok_or_else(|| "поле version: нужно целое число не меньше 1".to_string())?;

    let request = check_text("request", object.get("request"), true)?.unwrap_or_default();
    let branch = check_text("branch", object.get("branch"), false)?;

    let exit_code = match object.get("exit_code") {
        None | Some(Value::Null) => None,
        Some(Value::Number(number)) => match number.as_i64() {
            Some(code) => Some(code),
            None => return Err("поле exit_code: нужно целое число или null".into()),
        },
        Some(_) => return Err("поле exit_code: нужно целое число или null".into()),
    };

    let verdict = match object.get("verdict").and_then(Value::as_str) {
        Some(verdict) if VERDICTS.contains(&verdict) => verdict.to_string(),
        _ => {
            return Err(format!("поле verdict: допустимы {}", VERDICTS.join(", ")));
        }
    };

    let run_kind = match object.get("run_kind") {
        None => "real".to_string(),
        Some(Value::String(kind)) if RUN_KINDS.contains(&kind.as_str()) => kind.clone(),
        Some(_) => return Err("неизвестный тип прогона".into()),
    };

    let failure_class = match object.get("failure_class") {
        None | Some(Value::Null) => None,
        Some(Value::String(cause)) => {
            if !FAILURE_CLASSES.contains(&cause.as_str()) || verdict != "rejected" {
                return Err(
                    "failure_class допустим только для rejected и должен быть известным кодом"
                        .into(),
                );
            }
            Some(cause.clone())
        }
        Some(_) => {
            return Err(
                "failure_class допустим только для rejected и должен быть известным кодом".into(),
            );
        }
    }
    .or_else(|| {
        if verdict == "rejected" {
            Some("unknown".to_string())
        } else {
            None
        }
    });

    let reviewer = check_text("reviewer", object.get("reviewer"), false)?;

    let iterations = match object.get("iterations") {
        None => 1,
        Some(Value::Number(number)) => number
            .as_i64()
            .filter(|value| *value >= 1)
            .ok_or_else(|| "поле iterations: нужно целое число не меньше 1".to_string())?,
        Some(_) => return Err("поле iterations: нужно целое число не меньше 1".into()),
    };

    let human_override = match object.get("human_override") {
        None => false,
        Some(Value::Bool(value)) => *value,
        Some(_) => return Err("поле human_override: нужно true или false".into()),
    };

    let notes = check_text("notes", object.get("notes"), false)?;

    Ok(Record {
        ts,
        skill,
        version,
        request,
        branch,
        exit_code,
        verdict,
        run_kind,
        failure_class,
        reviewer,
        iterations,
        human_override,
        notes,
    })
}

/// Дописывает запись в журнал, не меняя прежние строки.
pub fn append_record(path: &Path, record: &Record) -> Result<(), String> {
    let value = serde_json::to_value(record).map_err(|error| error.to_string())?;
    let validated = validate_record(&value)?;
    let line = serde_json::to_string(&validated).map_err(|error| error.to_string())?;
    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            fs::create_dir_all(parent).map_err(|error| error.to_string())?;
        }
    }
    let mut options = OpenOptions::new();
    options.create(true).append(true).read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let mut file = options.open(path).map_err(|error| error.to_string())?;
    let mut content = format!("{line}\n");
    let len = file.metadata().map(|meta| meta.len()).unwrap_or(0);
    if len > 0 {
        if file.seek(SeekFrom::End(-1)).is_ok() {
            let mut last = [0u8; 1];
            if file.read_exact(&mut last).is_ok() && last[0] != b'\n' {
                content = format!("\n{content}");
            }
        }
        let _ = file.seek(SeekFrom::End(0));
    }
    file.write_all(content.as_bytes())
        .map_err(|error| error.to_string())
}

struct UniqueObject(Value);

impl<'de> Deserialize<'de> for UniqueObject {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: serde::Deserializer<'de>,
    {
        struct Visitor;
        impl<'de> serde::de::Visitor<'de> for Visitor {
            type Value = UniqueObject;

            fn expecting(&self, formatter: &mut std::fmt::Formatter) -> std::fmt::Result {
                formatter.write_str("JSON object")
            }

            fn visit_map<A>(self, mut map: A) -> Result<Self::Value, A::Error>
            where
                A: serde::de::MapAccess<'de>,
            {
                let mut object = serde_json::Map::new();
                while let Some((key, value)) = map.next_entry::<String, Value>()? {
                    if object.insert(key, value).is_some() {
                        return Err(serde::de::Error::custom("повтор поля JSON"));
                    }
                }
                Ok(UniqueObject(Value::Object(object)))
            }
        }
        deserializer.deserialize_map(Visitor)
    }
}

#[derive(Debug, Clone)]
pub struct JournalRow {
    pub line: usize,
    pub record: Option<Record>,
    pub error: Option<String>,
}

/// Читает журнал. Ошибки отдельных строк возвращаются в JournalRow, не прерывая чтение.
pub fn read_journal(path: &Path) -> Result<Vec<JournalRow>, String> {
    let bytes = fs::read(path).map_err(|error| error.to_string())?;
    let text = String::from_utf8(bytes).map_err(|error| error.to_string())?;
    let mut result = Vec::new();
    for (index, line) in text.lines().enumerate() {
        let number = index + 1;
        if line.trim().is_empty() {
            continue;
        }
        let parsed: Result<UniqueObject, _> = serde_json::from_str(line);
        let value = match parsed {
            Ok(UniqueObject(value)) => value,
            Err(error) => {
                let message = error.to_string();
                let message = if message.contains("invalid type") {
                    "запись должна быть объектом JSON".to_string()
                } else {
                    message
                };
                result.push(JournalRow {
                    line: number,
                    record: None,
                    error: Some(message),
                });
                continue;
            }
        };
        match validate_record(&value) {
            Ok(record) => result.push(JournalRow {
                line: number,
                record: Some(record),
                error: None,
            }),
            Err(error) => result.push(JournalRow {
                line: number,
                record: None,
                error: Some(error),
            }),
        }
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn text(value: &str) -> Result<Option<String>, String> {
        check_text("request", Some(&Value::String(value.to_string())), true)
    }

    #[test]
    fn safe_mentions_pass() {
        for value in [
            "проверь, нет ли секрета в рендере",
            "проверь тег у Secret-манифеста",
            "проверь токен доступа",
            "проверь API key",
            "проверь пароль",
            "проверь секрет: есть ли утечка",
            "проверь токен: действителен ли",
            "secret: check",
            "token: check in render",
        ] {
            assert!(text(value).is_ok(), "должно пройти: {value}");
        }
    }

    #[test]
    fn secret_values_are_rejected() {
        for value in [
            "token=abc",
            "token: abc",
            "пароль: abc",
            "secret: abc",
            "password: qwerty",
            "пароль: вася",
            "секрет: абв",
            "token: вася",
            "пароль=секрет",
            "token=abc123",
            "secret: hunter2",
            "token: \"abc\"",
            "пароль: FAKE_MARKER",
            "Bearer FAKE_MARKER",
            "--api-key FAKE_MARKER",
            "access_token=FAKE_MARKER",
            "secret FAKE_MARKER",
            "-----BEGIN RSA PRIVATE KEY-----",
            "https://user:FAKE_MARKER@host.invalid",
            "{\"token\": \"FAKE_MARKER\"}",
        ] {
            assert!(text(value).is_err(), "должно отклониться: {value}");
        }
    }

    #[test]
    fn record_validates_and_rejects_duplicates() {
        let dir = std::env::temp_dir().join("skill-harness-runlog-test");
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let journal = dir.join("runs.jsonl");
        let record = Record {
            ts: "2026-12-27T10:15:00+03:00".into(),
            skill: "demo-skill".into(),
            version: 1,
            request: "проверь тег".into(),
            branch: None,
            exit_code: Some(1),
            verdict: "ok".into(),
            run_kind: "real".into(),
            failure_class: None,
            reviewer: Some("ревьюер".into()),
            iterations: 1,
            human_override: false,
            notes: None,
        };
        append_record(&journal, &record).unwrap();
        let rows = read_journal(&journal).unwrap();
        assert_eq!(rows.len(), 1);
        assert!(rows[0].error.is_none());
        fs::write(
            &journal,
            "{\"ts\": \"2026-12-27T10:15:00+03:00\", \"ts\": \"2026-12-27T10:15:00+03:00\"}\n",
        )
        .unwrap();
        let rows = read_journal(&journal).unwrap();
        assert!(rows[0].error.as_deref().unwrap().contains("повтор"));
        let _ = fs::remove_dir_all(&dir);
    }
}
