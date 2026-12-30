use chrono::{Local, SecondsFormat};
use clap::{Parser, Subcommand};
use skill_harness::brief::{find_skill, read_version, run_brief};
use skill_harness::check::run_check;
use skill_harness::report::run_report;
use skill_harness::runlog::{append_record, validate_record, Record, RUN_KINDS};
use skill_harness::util::repo_root;
use skill_harness::validate::run_validate;
use std::path::PathBuf;
use std::process::ExitCode;

#[derive(Parser)]
#[command(
    name = "skill-harness",
    version,
    about = "Локальные инструменты skill-harness: валидатор, журнал прогонов и отчёты"
)]
struct Cli {
    /// Корень репозитория skill-harness (по умолчанию текущий каталог или SKILL_HARNESS_ROOT)
    #[arg(long, global = true)]
    root: Option<PathBuf>,
    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand)]
enum Commands {
    /// Проверить контракты скиллов, ссылки и таблицу регрессий
    Validate {
        #[arg(long)]
        skills_dir: Option<PathBuf>,
        #[arg(long)]
        regress: Option<PathBuf>,
        #[arg(long)]
        no_regress: bool,
        #[arg(long)]
        strict: bool,
    },
    /// Локальная приёмка: строгий валидатор, тесты unittest и сверка REGRESS.md
    Check {
        #[arg(long)]
        skills_dir: Option<PathBuf>,
        #[arg(long)]
        regress: Option<PathBuf>,
    },
    /// Добавить запись о прогоне скилла в журнал
    Log {
        #[arg(long)]
        journal: Option<PathBuf>,
        #[arg(long)]
        skills_dir: Option<PathBuf>,
        #[arg(long)]
        skill: String,
        #[arg(long)]
        request: String,
        #[arg(long)]
        version: Option<i64>,
        #[arg(long)]
        branch: Option<String>,
        #[arg(long)]
        exit_code: Option<i64>,
        #[arg(long)]
        verdict: String,
        #[arg(long, default_value = "real")]
        run_kind: String,
        #[arg(long)]
        failure_class: Option<String>,
        #[arg(long)]
        reviewer: Option<String>,
        #[arg(long, default_value_t = 1)]
        iterations: i64,
        #[arg(long)]
        human_override: bool,
        #[arg(long)]
        notes: Option<String>,
    },
    /// Отчёт по версиям скиллов
    Report {
        #[arg(long)]
        journal: Option<PathBuf>,
        #[arg(long)]
        skills_dir: Option<PathBuf>,
        #[arg(long, default_value = "real")]
        run_kind: String,
        #[arg(long, default_value_t = 5)]
        window: usize,
        #[arg(long, default_value_t = 0.6)]
        threshold: f64,
        #[arg(long)]
        json: bool,
    },
    /// Собрать локальное задание на пересмотр текущей версии
    Brief {
        #[arg(long)]
        skill: String,
        #[arg(long)]
        skills_dir: Option<PathBuf>,
        #[arg(long)]
        regress: Option<PathBuf>,
        #[arg(long)]
        journal: Option<PathBuf>,
    },
}

fn resolve_skills_dir(root: &PathBuf, value: Option<PathBuf>) -> PathBuf {
    value.unwrap_or_else(|| root.join("skills"))
}

fn resolve_regress(root: &PathBuf, value: Option<PathBuf>) -> PathBuf {
    value.unwrap_or_else(|| root.join("kit").join("REGRESS.md"))
}

fn resolve_journal(root: &PathBuf, value: Option<PathBuf>) -> PathBuf {
    value.unwrap_or_else(|| root.join("runs").join("runs.jsonl"))
}

fn run_log(
    root: &PathBuf,
    journal: PathBuf,
    skills_dir: PathBuf,
    args: LogArgs,
) -> i32 {
    let skill_file = match find_skill(&skills_dir, &args.skill) {
        Ok(path) => path,
        Err(error) => {
            println!("ERROR: {error}");
            return 2;
        }
    };
    let version = match args.version {
        Some(version) => version,
        None => match read_version(&skill_file) {
            Ok(version) => version,
            Err(error) => {
                println!("ERROR: {error}");
                return 2;
            }
        },
    };
    let _ = root;
    let record = Record {
        ts: Local::now()
            .fixed_offset()
            .to_rfc3339_opts(SecondsFormat::Secs, false),
        skill: args.skill,
        version,
        request: args.request,
        branch: args.branch,
        exit_code: args.exit_code,
        verdict: args.verdict,
        run_kind: args.run_kind,
        failure_class: args.failure_class,
        reviewer: args.reviewer,
        iterations: args.iterations,
        human_override: args.human_override,
        notes: args.notes,
    };
    let value = match serde_json::to_value(&record) {
        Ok(value) => value,
        Err(error) => {
            println!("ERROR: запись отклонена: {error}");
            return 2;
        }
    };
    if let Err(error) = validate_record(&value) {
        println!("ERROR: запись отклонена: {error}");
        return 2;
    }
    if let Err(error) = append_record(&journal, &record) {
        println!("ERROR: запись отклонена: {error}");
        return 2;
    }
    println!("Запись добавлена: {}", journal.display());
    0
}

struct LogArgs {
    skill: String,
    request: String,
    version: Option<i64>,
    branch: Option<String>,
    exit_code: Option<i64>,
    verdict: String,
    run_kind: String,
    failure_class: Option<String>,
    reviewer: Option<String>,
    iterations: i64,
    human_override: bool,
    notes: Option<String>,
}

fn main() -> ExitCode {
    let cli = Cli::parse();
    let root = repo_root(&cli.root);
    let code = match cli.command {
        Commands::Validate {
            skills_dir,
            regress,
            no_regress,
            strict,
        } => {
            let (code, _) = run_validate(
                &root,
                &resolve_skills_dir(&root, skills_dir),
                &resolve_regress(&root, regress),
                no_regress,
                strict,
                None,
            );
            code
        }
        Commands::Check {
            skills_dir,
            regress,
        } => run_check(
            &root,
            &resolve_skills_dir(&root, skills_dir),
            &resolve_regress(&root, regress),
        ),
        Commands::Log {
            journal,
            skills_dir: dir,
            skill,
            request,
            version,
            branch,
            exit_code,
            verdict,
            run_kind,
            failure_class,
            reviewer,
            iterations,
            human_override,
            notes,
        } => {
            if !RUN_KINDS.contains(&run_kind.as_str()) {
                println!("ERROR: запись отклонена: неизвестный тип прогона");
                return ExitCode::from(2);
            }
            run_log(
                &root,
                resolve_journal(&root, journal),
                resolve_skills_dir(&root, dir),
                LogArgs {
                    skill,
                    request,
                    version,
                    branch,
                    exit_code,
                    verdict,
                    run_kind,
                    failure_class,
                    reviewer,
                    iterations,
                    human_override,
                    notes,
                },
            )
        }
        Commands::Report {
            journal,
            skills_dir: dir,
            run_kind,
            window,
            threshold,
            json,
        } => {
            if !RUN_KINDS.contains(&run_kind.as_str()) {
                eprintln!("ERROR: неизвестный тип прогона");
                return ExitCode::from(2);
            }
            run_report(
                &resolve_journal(&root, journal),
                &resolve_skills_dir(&root, dir),
                &run_kind,
                window,
                threshold,
                json,
            )
        }
        Commands::Brief {
            skill,
            skills_dir: dir,
            regress,
            journal,
        } => run_brief(
            &root,
            &skill,
            &resolve_skills_dir(&root, dir),
            &resolve_regress(&root, regress),
            &resolve_journal(&root, journal),
        ),
    };
    ExitCode::from(code as u8)
}
