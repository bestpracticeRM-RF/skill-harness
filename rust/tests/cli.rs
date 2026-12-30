use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

fn binary() -> &'static str {
    env!("CARGO_BIN_EXE_skill-harness")
}

fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("repo root")
        .to_path_buf()
}

fn run(args: &[&str]) -> Output {
    Command::new(binary()).args(args).output().expect("run binary")
}

fn stdout(output: &Output) -> String {
    String::from_utf8_lossy(&output.stdout).into_owned()
}

fn copy_dir(source: &Path, target: &Path) {
    fs::create_dir_all(target).unwrap();
    for entry in fs::read_dir(source).unwrap().flatten() {
        let path = entry.path();
        let destination = target.join(entry.file_name());
        if path.is_dir() {
            copy_dir(&path, &destination);
        } else {
            fs::copy(&path, &destination).unwrap();
        }
    }
}

fn temp_project() -> tempfile::TempDir {
    let temp = tempfile::tempdir().unwrap();
    let root = repo_root();
    copy_dir(&root.join("skills"), &temp.path().join("skills"));
    copy_dir(&root.join("kit"), &temp.path().join("kit"));
    temp
}

#[test]
fn validate_repo_passes_strict() {
    let root = repo_root();
    let output = run(&[
        "validate",
        "--root",
        root.to_str().unwrap(),
        "--strict",
    ]);
    assert_eq!(output.status.code(), Some(0), "{}", stdout(&output));
    assert!(stdout(&output).contains("ошибок: 0"));
}

#[test]
fn report_sample_matches_expected() {
    let root = repo_root();
    let journal = root.join("runs").join("runs.sample.jsonl");
    let output = run(&[
        "report",
        "--root",
        root.to_str().unwrap(),
        "--journal",
        journal.to_str().unwrap(),
        "--json",
    ]);
    assert_eq!(output.status.code(), Some(0), "{}", stdout(&output));
    let payload: Value = serde_json::from_str(&stdout(&output)).unwrap();
    assert_eq!(payload["records"], 4);
    assert_eq!(payload["run_kind"], "real");
    assert_eq!(payload["invalid"], serde_json::json!([]));
    assert_eq!(payload["versions"]["example-check-image-tag"]["1"]["ok"], 2);
    assert_eq!(payload["versions"]["example-check-image-tag"]["1"]["rejected"], 1);
    assert_eq!(payload["skills"]["example-check-image-tag"]["version"], 1);
}

#[test]
fn log_report_and_brief_workflow() {
    let temp = temp_project();
    let root = temp.path().to_str().unwrap();
    let log = |extra: &[&str]| -> Output {
        let mut args = vec![
            "log",
            "--root",
            root,
            "--skill",
            "example-check-image-tag",
            "--request",
            "проверь тег у demo-api",
        ];
        args.extend_from_slice(extra);
        run(&args)
    };
    let ok = log(&["--exit-code", "1", "--verdict", "ok", "--reviewer", "ревьюер"]);
    assert_eq!(ok.status.code(), Some(0), "{}", stdout(&ok));
    let rejected = log(&[
        "--verdict",
        "rejected",
        "--failure-class",
        "skill",
        "--notes",
        "PRIVATE_NOTE",
    ]);
    assert_eq!(rejected.status.code(), Some(0), "{}", stdout(&rejected));
    let practice = log(&["--verdict", "ok", "--run-kind", "regression"]);
    assert_eq!(practice.status.code(), Some(0), "{}", stdout(&practice));

    let report = run(&["report", "--root", root, "--json"]);
    assert_eq!(report.status.code(), Some(0), "{}", stdout(&report));
    let payload: Value = serde_json::from_str(&stdout(&report)).unwrap();
    assert_eq!(payload["records"], 2);
    assert_eq!(payload["skills"]["example-check-image-tag"]["ok"], 1);
    assert_eq!(payload["skills"]["example-check-image-tag"]["rejected"], 1);
    assert_eq!(
        payload["skills"]["example-check-image-tag"]["failure_classes"]["skill"],
        1
    );

    let brief = run(&["brief", "--root", root, "--skill", "example-check-image-tag"]);
    let text = stdout(&brief);
    assert_eq!(brief.status.code(), Some(0), "{text}");
    assert!(text.contains("Рабочих прогонов этой версии — 2."));
    assert!(text.contains("Строка 2, причина skill"));
    assert!(!text.contains("PRIVATE_NOTE"));
    assert!(text.contains("R-010 (выбор, вручную)"));
    assert!(text.contains("R-011 (контрпример, вручную)"));
}

#[test]
fn log_rejects_short_and_cyrillic_secrets() {
    let temp = temp_project();
    let root = temp.path().to_str().unwrap();
    for request in ["token: abc", "пароль: вася", "secret: abc", "token=abc"] {
        let output = run(&[
            "log",
            "--root",
            root,
            "--skill",
            "example-check-image-tag",
            "--request",
            request,
            "--verdict",
            "ok",
        ]);
        assert_eq!(output.status.code(), Some(2), "{request}: {}", stdout(&output));
        assert!(stdout(&output).contains("секрет"), "{request}");
    }
    let journal = temp.path().join("runs").join("runs.jsonl");
    assert!(!journal.exists());
    for request in ["secret: check", "проверь секрет: есть ли утечка"] {
        let output = run(&[
            "log",
            "--root",
            root,
            "--skill",
            "example-check-image-tag",
            "--request",
            request,
            "--verdict",
            "ok",
        ]);
        assert_eq!(output.status.code(), Some(0), "{request}: {}", stdout(&output));
    }
}

#[test]
fn validate_catches_trigger_overlap_with_case_and_spaces() {
    let temp = temp_project();
    let skill_file = temp
        .path()
        .join("skills")
        .join("example-check-image-tag")
        .join("SKILL.md");
    let original = fs::read_to_string(&skill_file).unwrap();
    let modified = original.replace(
        "not_for:\n  - \"какой образ запущен в кластере\"\n",
        "not_for:\n  - \"  ПРОВЕРЬ   тег образа в рендере  \"\n",
    );
    assert_ne!(original, modified);
    fs::write(&skill_file, modified).unwrap();
    let output = run(&["validate", "--root", temp.path().to_str().unwrap(), "--strict"]);
    assert_eq!(output.status.code(), Some(1), "{}", stdout(&output));
    assert!(stdout(&output).contains("пересекаются"));
}

#[test]
fn validate_requires_selection_counterexample() {
    let temp = temp_project();
    let regress = temp.path().join("kit").join("REGRESS.md");
    let original = fs::read_to_string(&regress).unwrap();
    let modified = original.replace("| контрпример |", "| выбор |");
    assert_ne!(original, modified);
    fs::write(&regress, modified).unwrap();
    let output = run(&["validate", "--root", temp.path().to_str().unwrap()]);
    assert_eq!(output.status.code(), Some(1), "{}", stdout(&output));
    assert!(stdout(&output).contains("нет активных случаев — контрпример"));
}
