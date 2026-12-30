use std::env;
use std::path::{Component, Path, PathBuf};
use std::process::{Command, Stdio};

/// Корень репозитория: --root, переменная SKILL_HARNESS_ROOT или текущий каталог.
pub fn repo_root(root: &Option<PathBuf>) -> PathBuf {
    if let Some(root) = root {
        return root.clone();
    }
    if let Ok(value) = env::var("SKILL_HARNESS_ROOT") {
        if !value.trim().is_empty() {
            return PathBuf::from(value);
        }
    }
    env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

/// Путь для вывода: относительно корня и с прямыми слешами, если возможно.
pub fn rel(root: &Path, path: &Path) -> String {
    let root_resolved = root.canonicalize().unwrap_or_else(|_| root.to_path_buf());
    let path_resolved = path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
    if let Ok(stripped) = path_resolved.strip_prefix(&root_resolved) {
        return stripped.to_string_lossy().replace('\\', "/");
    }
    path.to_string_lossy().replace('\\', "/")
}

/// Лексическая нормализация пути без обращения к файловой системе.
pub fn normalize_lexical(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for component in path.components() {
        match component {
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// Ищет интерпретатор Python для unittest и проверки синтаксиса `.py`.
pub fn find_python() -> Option<String> {
    if let Ok(value) = env::var("PYTHON") {
        if !value.trim().is_empty() {
            return Some(value);
        }
    }
    let candidates: &[&str] = if cfg!(windows) {
        &["python", "python3"]
    } else {
        &["python3", "python"]
    };
    for candidate in candidates {
        let ok = Command::new(candidate)
            .arg("--version")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|status| status.success())
            .unwrap_or(false);
        if ok {
            return Some((*candidate).to_string());
        }
    }
    None
}
