use crate::runlog::{read_journal, Record};
use chrono::DateTime;
use serde::Serialize;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::path::Path;

#[derive(Debug, Clone, Serialize)]
pub struct Summary {
    pub version: i64,
    pub runs: usize,
    pub evaluated: usize,
    pub ok: usize,
    pub rejected: usize,
    #[serde(rename = "needs-data")]
    pub needs_data: usize,
    pub aborted: usize,
    pub first_try: usize,
    pub first_try_rate: Option<f64>,
    pub overrides: usize,
    pub last: String,
    pub recent_ok_rate: Option<f64>,
    pub degrading: bool,
    pub failure_classes: BTreeMap<String, usize>,
}

#[derive(Debug, Clone, Serialize)]
struct InvalidIssue {
    line: usize,
    error: String,
}

#[derive(Serialize)]
struct Payload {
    journal: String,
    run_kind: String,
    records: usize,
    invalid: Vec<InvalidIssue>,
    versions: BTreeMap<String, BTreeMap<String, Summary>>,
    skills: BTreeMap<String, Summary>,
    unused: Vec<String>,
    unknown: Vec<String>,
}

pub fn known_skills(skills_dir: &Path) -> HashSet<String> {
    let Ok(entries) = fs::read_dir(skills_dir) else {
        return HashSet::new();
    };
    entries
        .flatten()
        .filter_map(|entry| {
            let path = entry.path();
            let name = entry.file_name().to_string_lossy().into_owned();
            if name.starts_with('.') || name.starts_with('_') {
                return None;
            }
            if path.join("SKILL.md").is_file() {
                Some(name)
            } else {
                None
            }
        })
        .collect()
}

fn round3(value: f64) -> f64 {
    (value * 1000.0).round() / 1000.0
}

pub fn summarize(records: &[Record], window: usize, threshold: f64) -> Summary {
    let mut ordered: Vec<&Record> = records.iter().collect();
    ordered.sort_by_key(|row| DateTime::parse_from_rfc3339(&row.ts).ok());
    let mut outcomes: HashMap<&str, usize> = HashMap::new();
    for row in &ordered {
        *outcomes.entry(row.verdict.as_str()).or_insert(0) += 1;
    }
    let evaluated: Vec<&Record> = ordered
        .iter()
        .copied()
        .filter(|row| row.verdict == "ok" || row.verdict == "rejected")
        .collect();
    let first = evaluated
        .iter()
        .filter(|row| row.verdict == "ok" && row.iterations == 1)
        .count();
    let recent: &[&Record] = if evaluated.len() > window {
        &evaluated[evaluated.len() - window..]
    } else {
        &evaluated[..]
    };
    let recent_ok = recent.iter().filter(|row| row.verdict == "ok").count();
    let rate = if recent.is_empty() {
        None
    } else {
        Some(recent_ok as f64 / recent.len() as f64)
    };
    let last = ordered
        .last()
        .and_then(|row| DateTime::parse_from_rfc3339(&row.ts).ok())
        .map(|datetime| datetime.format("%Y-%m-%d").to_string())
        .unwrap_or_default();
    let mut failure_classes: BTreeMap<String, usize> = BTreeMap::new();
    for row in ordered.iter().filter(|row| row.verdict == "rejected") {
        if let Some(code) = &row.failure_class {
            *failure_classes.entry(code.clone()).or_insert(0) += 1;
        }
    }
    Summary {
        version: ordered.first().map(|row| row.version).unwrap_or(0),
        runs: ordered.len(),
        evaluated: evaluated.len(),
        ok: *outcomes.get("ok").unwrap_or(&0),
        rejected: *outcomes.get("rejected").unwrap_or(&0),
        needs_data: *outcomes.get("needs-data").unwrap_or(&0),
        aborted: *outcomes.get("aborted").unwrap_or(&0),
        first_try: first,
        first_try_rate: if evaluated.is_empty() {
            None
        } else {
            Some(round3(first as f64 / evaluated.len() as f64))
        },
        overrides: ordered.iter().filter(|row| row.human_override).count(),
        last,
        recent_ok_rate: rate.map(round3),
        degrading: recent.len() == window && rate.unwrap_or(1.0) < threshold,
        failure_classes,
    }
}

pub fn collect(
    records: &[Record],
    window: usize,
    threshold: f64,
) -> BTreeMap<String, BTreeMap<i64, Summary>> {
    let mut groups: BTreeMap<(String, i64), Vec<Record>> = BTreeMap::new();
    for record in records {
        groups
            .entry((record.skill.clone(), record.version))
            .or_default()
            .push(record.clone());
    }
    let mut result: BTreeMap<String, BTreeMap<i64, Summary>> = BTreeMap::new();
    for ((skill, version), rows) in groups {
        result
            .entry(skill)
            .or_default()
            .insert(version, summarize(&rows, window, threshold));
    }
    result
}

pub fn run_report(
    journal: &Path,
    skills_dir: &Path,
    run_kind: &str,
    window: usize,
    threshold: f64,
    json_output: bool,
) -> i32 {
    if window < 1 || !(0.0..=1.0).contains(&threshold) {
        eprintln!("ERROR: --window должен быть от 1, --threshold от 0 до 1");
        return 2;
    }
    let known = known_skills(skills_dir);
    let journal_exists = journal.exists();
    if !journal_exists && !json_output {
        println!("Журнал не найден: {}", journal.display());
    }
    let rows = if journal_exists {
        match read_journal(journal) {
            Ok(rows) => rows,
            Err(error) => {
                eprintln!("ERROR: журнал или каталог скиллов не читается ({error})");
                return 2;
            }
        }
    } else {
        Vec::new()
    };

    let records: Vec<Record> = rows
        .iter()
        .filter_map(|row| row.record.as_ref())
        .filter(|record| record.run_kind == run_kind)
        .cloned()
        .collect();
    let invalid: Vec<InvalidIssue> = rows
        .iter()
        .filter_map(|row| {
            row.error.as_ref().map(|error| InvalidIssue {
                line: row.line,
                error: error.clone(),
            })
        })
        .collect();
    let versions = collect(&records, window, threshold);

    let mut skills: BTreeMap<String, Summary> = BTreeMap::new();
    for (name, items) in &versions {
        if let Some((_, summary)) = items.iter().next_back() {
            skills.insert(name.clone(), summary.clone());
        }
    }
    let mut unused: Vec<String> = known
        .iter()
        .filter(|name| !versions.contains_key(*name))
        .cloned()
        .collect();
    unused.sort();
    let mut unknown: Vec<String> = if known.is_empty() {
        Vec::new()
    } else {
        versions
            .keys()
            .filter(|name| !known.contains(*name))
            .cloned()
            .collect()
    };
    unknown.sort();

    let versions_json: BTreeMap<String, BTreeMap<String, Summary>> = versions
        .iter()
        .map(|(skill, items)| {
            (
                skill.clone(),
                items
                    .iter()
                    .map(|(version, summary)| (version.to_string(), summary.clone()))
                    .collect(),
            )
        })
        .collect();

    if json_output {
        let payload = Payload {
            journal: journal.to_string_lossy().into_owned(),
            run_kind: run_kind.to_string(),
            records: records.len(),
            invalid: invalid.clone(),
            versions: versions_json,
            skills,
            unused,
            unknown,
        };
        match serde_json::to_string_pretty(&payload) {
            Ok(text) => println!("{text}"),
            Err(error) => {
                eprintln!("ERROR: {error}");
                return 2;
            }
        }
        return if invalid.is_empty() { 0 } else { 1 };
    }

    println!("Журнал: {}", journal.display());
    println!(
        "Тип: {}. Записей: {}, недействительных: {}",
        run_kind,
        records.len(),
        invalid.len()
    );
    if versions.is_empty() {
        println!("Записей для выбранного типа нет.");
    }
    for (name, items) in &versions {
        for (version, item) in items {
            let first = match item.first_try_rate {
                Some(rate) => format!("{:.0}%", rate * 100.0),
                None => "—".to_string(),
            };
            println!(
                "{name} v{version} | прогонов {} | ok {} | отклонено {} | нужны данные {} | прервано {} | с первой попытки {} | решений человека {} | {}",
                item.runs,
                item.ok,
                item.rejected,
                item.needs_data,
                item.aborted,
                first,
                item.overrides,
                item.last
            );
            if item.evaluated < window {
                println!(
                    "  недостаточно данных для оценки ({}/{})",
                    item.evaluated, window
                );
            } else if item.degrading {
                println!(
                    "  деградирует — за последние {window} оценок успех {:.0}%",
                    item.recent_ok_rate.unwrap_or(0.0) * 100.0
                );
            }
            if !item.failure_classes.is_empty() {
                let causes: Vec<String> = item
                    .failure_classes
                    .iter()
                    .map(|(code, count)| format!("{code} x {count}"))
                    .collect();
                println!("  причины отклонений — {}", causes.join(", "));
            }
        }
    }
    for name in &unknown {
        println!("- {name}: есть в журнале, но нет в каталоге скиллов");
    }
    for name in &unused {
        println!("- {name}: ни одного прогона выбранного типа");
    }
    for issue in &invalid {
        println!("- строка {}: {}", issue.line, issue.error);
    }
    if invalid.is_empty() {
        0
    } else {
        1
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(ts: &str, version: i64, verdict: &str, iterations: i64) -> Record {
        Record {
            ts: ts.into(),
            skill: "demo".into(),
            version,
            request: "test".into(),
            branch: None,
            exit_code: None,
            verdict: verdict.into(),
            run_kind: "real".into(),
            failure_class: if verdict == "rejected" {
                Some("skill".into())
            } else {
                None
            },
            reviewer: None,
            iterations,
            human_override: false,
            notes: None,
        }
    }

    #[test]
    fn versions_are_separate_and_neutral_outcomes_ignored() {
        let records = vec![
            record("2026-12-27T10:00:00+03:00", 1, "rejected", 1),
            record("2026-12-27T10:00:30+03:00", 1, "rejected", 1),
            record("2026-12-27T10:01:00+03:00", 2, "ok", 1),
            record("2026-12-27T10:02:00+03:00", 2, "needs-data", 1),
        ];
        let result = collect(&records, 2, 0.6);
        assert_eq!(result["demo"][&1].degrading, true);
        assert_eq!(result["demo"][&2].degrading, false);
        assert_eq!(result["demo"][&2].evaluated, 1);
        assert_eq!(result["demo"][&2].first_try_rate, Some(1.0));
    }
}
