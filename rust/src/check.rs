use crate::util::find_python;
use crate::validate::{run_validate, Case};
use std::collections::HashSet;
use std::path::Path;
use std::process::Command;

const RUNNER: &str = r#"
import sys, unittest

class Result(unittest.TextTestResult):
    def addSuccess(self, test):
        super().addSuccess(test)
        print("PASSED " + test.id(), flush=True)

loader = unittest.TestLoader()
suite = loader.discover(sys.argv[1])
if not suite.countTestCases():
    print("NO_TESTS")
    sys.exit(1)
runner = unittest.TextTestRunner(resultclass=Result, verbosity=1)
result = runner.run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
"#;

fn check_cases(cases: &[Case], passed: &HashSet<String>) -> bool {
    let mut failed = false;
    let mut manual: Vec<String> = Vec::new();
    for case in cases {
        if case.test == "вручную" {
            manual.push(case.id.clone());
        } else if !passed.contains(&case.test) {
            failed = true;
            println!(
                "ERROR {}: нет успешно выполненного теста {}",
                case.id, case.test
            );
        }
    }
    if !manual.is_empty() {
        println!("Проверить вручную — {}", manual.join(", "));
    }
    !failed
}

pub fn run_check(root: &Path, skills_dir: &Path, regress: &Path) -> i32 {
    let mut cases = Vec::new();
    let (status, _) = run_validate(root, skills_dir, regress, false, true, Some(&mut cases));
    if status != 0 {
        return status;
    }
    let tests_dir = root.join("tests");
    if !tests_dir.is_dir() {
        println!("ERROR: нет каталога tests");
        return 2;
    }
    let Some(python) = find_python() else {
        println!("ERROR: не найден Python для запуска тестов");
        return 2;
    };
    let output = Command::new(python)
        .arg("-c")
        .arg(RUNNER)
        .arg(&tests_dir)
        .current_dir(root)
        .output();
    let output = match output {
        Ok(output) => output,
        Err(error) => {
            println!("ERROR: не удалось запустить тесты: {error}");
            return 2;
        }
    };
    let stdout = String::from_utf8_lossy(&output.stdout);
    let stderr = String::from_utf8_lossy(&output.stderr);
    print!("{stdout}");
    print!("{stderr}");
    if stdout.lines().any(|line| line.trim() == "NO_TESTS") {
        println!("ERROR: тесты не найдены");
        return 1;
    }
    let passed: HashSet<String> = stdout
        .lines()
        .filter_map(|line| line.strip_prefix("PASSED "))
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .map(str::to_string)
        .collect();
    let covered = check_cases(&cases, &passed);
    if output.status.success() && covered {
        0
    } else {
        1
    }
}
