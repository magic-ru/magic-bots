//! Ограниченный журнал событий активной игровой сессии.
use clap::Parser;
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    path::PathBuf,
    time::{Duration, Instant},
};

#[derive(Parser)]
#[command(name = "scout")]
struct Args {
    #[arg(short = 'u', long)]
    login: Option<String>,
    #[arg(short = 'p', long)]
    password: Option<String>,
    #[arg(long,value_parser=["GETROOM","GETSPELLBOOK","GETBATTLEINFO","CHARPOSITION","GETROOMOBJECTS"])]
    request: Vec<String>,
    #[arg(long)]
    host: Option<String>,
    #[arg(long)]
    port: Option<u16>,
    #[arg(long, default_value_t = 0)]
    char: usize,
    #[arg(long, default_value_t = 60)]
    seconds: u64,
    #[arg(long)]
    output: Option<PathBuf>,
    #[arg(long)]
    quiet: bool,
}

pub fn run(args: &[String], config: &Value) -> anyhow::Result<()> {
    let a = Args::try_parse_from(std::iter::once("scout".to_owned()).chain(args.iter().cloned()))?;
    let login = a
        .login
        .or_else(|| std::env::var("MAGIC_LOGIN").ok())
        .unwrap_or_default();
    let password = a
        .password
        .or_else(|| std::env::var("MAGIC_PASSWORD").ok())
        .unwrap_or_default();
    let output = a.output.unwrap_or_else(|| {
        PathBuf::from(format!(
            "logs/{}.jsonl",
            chrono::Local::now().format("%Y%m%d-%H%M%S-%f")
        ))
    });
    anyhow::ensure!(
        !login.is_empty() && !password.is_empty(),
        "нужны --login и --password"
    );
    anyhow::ensure!(a.seconds <= 3600, "длительность ограничена одним часом");
    let host = a
        .host
        .as_deref()
        .or(config["game"]["host"].as_str())
        .unwrap_or("127.0.0.1");
    let port = a
        .port
        .or_else(|| {
            config["game"]["port"]
                .as_u64()
                .and_then(|n| u16::try_from(n).ok())
        })
        .unwrap_or(4443);
    let mut client = crate::client::Client::connect(host, port, &login, &password, a.char)
        .map_err(|_| anyhow::anyhow!("вход не выполнен; проверьте настройки и активный сервер"))?;
    for command in &a.request {
        client.send(command, json!({}))?;
    }
    if let Some(parent) = output.parent().filter(|p| !p.as_os_str().is_empty()) {
        std::fs::create_dir_all(parent)?;
    }
    let result = (|| -> anyhow::Result<BTreeMap<String, usize>> {
        let mut out = std::fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&output)?;
        let mut counts = BTreeMap::new();
        let deadline = Instant::now() + Duration::from_secs(a.seconds);
        while Instant::now() < deadline {
            client.pump(Duration::from_millis(250))?;
            for event in client.drain_events() {
                let kind = event["type"]
                    .as_str()
                    .filter(|k| safe_kind(k))
                    .unwrap_or("OTHER");
                *counts.entry(kind.to_owned()).or_insert(0) += 1;
                // Только тип пакета: payload может содержать имя, токен или данные аккаунта.
                use std::io::Write;
                writeln!(out, "{}", json!({"type":kind}))?;
                if !a.quiet {
                    println!("<- {kind}");
                }
            }
        }
        out.sync_all()?;
        Ok(counts)
    })();
    client.close();
    let counts = result?;
    println!("записано {}", output.display());
    for (kind, n) in counts {
        println!("{kind}: {n}");
    }
    Ok(())
}
fn safe_kind(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 40
        && s.bytes()
            .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_')
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn parser_rejects_arbitrary_requests() {
        assert!(
            Args::try_parse_from(["scout", "-u", "u", "-p", "p", "--request", "CHARCREATE"])
                .is_err()
        );
    }
    #[test]
    fn journal_kind_filter_is_bounded() {
        assert!(safe_kind("CHARPOSITION"));
        assert!(!safe_kind("login:password"));
        assert!(!safe_kind(""));
    }
}
