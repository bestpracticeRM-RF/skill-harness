use crate::report::known_skills;
use crate::runlog::{read_journal, Record};
use crate::validate::{parse_front_matter, validate_regress, Problems};
use regex::Regex;
use serde_yaml::Value;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

fn skill_re() -> &'static Regex {
    static CELL: OnceLock<Regex> = OnceLock::new();
    CELL.get_or_init(|| Regex::new(r"^[a-z0-9]+(?:-[a-z0-9]+)*$").expect("skill regex"))
}

fn is_symlink(path: &Path) -> bool {
    fs::symlink_metadata(path)
        .map(|meta| meta.file_type().is_symlink())
        .unwrap_or(false)
}

pub fn find_skill(directory: &Path, name: &str) -> Result<PathBuf, String> {
    if !skill_re().is_match(name) || name.chars().count() > 64 {
        return Err("нужно имя скилла без пути".into());
    }
    let path = directory.join(name).join("SKILL.md");
    let parent_symlink = path.parent().map(is_symlink).unwrap_or(false);
    if parent_symlink || is_symlink(&path) || !path.is_file() {
        return Err("скилла нет в выбранном каталоге или указан симлинк".into());
    }
    Ok(path)
}

pub fn read_version(skill_file: &Path) -> Result<i64, String> {
    let text = fs::read_to_string(skill_file).map_err(|error| error.to_string())?;
    let (map, _) = parse_front_matter(&text)?;
    let dir_name = skill_file
        .parent()
        .and_then(|parent| parent.file_name())
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_default();
    let name = map
        .get(Value::String("name".to_string()))
        .and_then(Value::as_str)
        .unwrap_or("");
    if name != dir_name {
        return Err("поле name не совпадает с каталогом".into());
    }
    let version = map
        .get(Value::String("version".to_string()))
        .and_then(Value::as_i64)
        .filter(|value| *value >= 1)
        .ok_or_else(|| "нужна целочисленная версия от 1".to_string())?;
    Ok(version)
}

pub fn run_brief(
    root: &Path,
    skill: &str,
    skills_dir: &Path,
    regress: &Path,
    journal: &Path,
) -> i32 {
    let prepared = (|| -> Result<(i64, Vec<crate::validate::Case>, Vec<crate::runlog::JournalRow>), (i32, String)> {
        let skill_file = find_skill(skills_dir, skill).map_err(|error| (2, error))?;
        let version = read_version(&skill_file).map_err(|error| (2, error))?;
        let mut cases = Vec::new();
        let mut problems = Problems::default();
        validate_regress(
            regress,
            root,
            &known_skills(skills_dir),
            &mut problems,
            Some(&mut cases),
        );
        if problems.has_errors() {
            return Err((
                1,
                "проверь таблицу случаев через validate_skills.py --strict".into(),
            ));
        }
        let rows = if journal.exists() {
            read_journal(journal).map_err(|error| (2, error))?
        } else {
            Vec::new()
        };
        Ok((version, cases, rows))
    })();
    let (version, cases, rows) = match prepared {
        Ok(value) => value,
        Err((code, message)) => {
            if code == 1 {
                eprintln!("ERROR: {message}");
            } else {
                eprintln!("ERROR: не удалось прочитать данные ({message})");
            }
            return code;
        }
    };

    let mut selected: Vec<(usize, Record)> = Vec::new();
    for row in rows {
        if let Some(error) = row.error {
            let _ = error;
            eprintln!("ERROR: строка журнала {} недействительна", row.line);
            return 1;
        }
        if let Some(record) = row.record {
            if record.skill == skill && record.version == version && record.run_kind == "real" {
                selected.push((row.line, record));
            }
        }
    }

    println!("# Пересмотр {skill} v{version}");
    println!("Открой skills/{skill}/SKILL.md и kit/REVISE.md.");
    let mut outcomes: BTreeMap<&str, usize> = BTreeMap::new();
    for (_, record) in &selected {
        *outcomes.entry(record.verdict.as_str()).or_insert(0) += 1;
    }
    println!("Рабочих прогонов этой версии — {}.", selected.len());
    for (verdict, count) in &outcomes {
        println!("- {verdict} x {count}");
    }
    for (line, record) in &selected {
        if record.verdict == "rejected" {
            println!(
                "- Строка {line}, причина {}, попыток {}.",
                record.failure_class.as_deref().unwrap_or("unknown"),
                record.iterations
            );
        }
    }
    println!("## Активные случаи в таблице регрессий");
    for case in &cases {
        if case.skill == skill {
            let kind = case.kind.as_deref().unwrap_or("вид не указан");
            println!("- {} ({}, {})", case.id, kind, case.test);
        }
    }
    if !outcomes.contains_key("rejected") {
        println!("Отклонений нет. Данных для изменения инструкции недостаточно.");
    } else {
        println!("Сверь замечания с результатами ревью. Отдели дефект инструкции от ошибок исполнения.");
        println!("Для подтверждённого дефекта предложи минимальный патч и тест, который воспроизводит сбой.");
    }
    0
}
