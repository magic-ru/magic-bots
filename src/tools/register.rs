//! Создание локальных игровых аккаунтов через утилиту Magic Server.
use crate::accounts;
use anyhow::{Context, Result, ensure};
use clap::Parser;
use serde_json::Value;
use std::{
    io::Write,
    process::{Command, Stdio},
    time::Duration,
};

#[derive(Parser)]
#[command(
    name = "magic-bots register",
    about = "Регистрация на своём Magic Server. Пароль можно задать в MAGIC_PASSWORD."
)]
struct Register {
    #[arg(long, default_value_t = 1)]
    count: u32,
    #[arg(long, default_value_t = 1)]
    from: u32,
    #[arg(long, default_value = "mwb")]
    prefix: String,
    #[arg(long)]
    password: Option<String>,
    #[arg(long, default_value_t = 1.5)]
    pause: f64,
    #[arg(long)]
    dry: bool,
    /// Контейнер локального сервера. Без флага используется установленный classic-passport-account.
    #[arg(long)]
    container: Option<String>,
    #[arg(long,default_value="podman",value_parser=["podman","docker"])]
    engine: String,
}
impl Register {
    fn logins(&self) -> Result<impl Iterator<Item = String> + '_> {
        ensure!(self.count > 0, "нужно указать число аккаунтов больше нуля");
        ensure!(
            !self.prefix.is_empty()
                && self
                    .prefix
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || c == '_'),
            "некорректный префикс"
        );
        let end = self
            .from
            .checked_add(self.count)
            .context("слишком большой диапазон")?;
        Ok((self.from..end).map(|i| format!("{}{i}@game.com", self.prefix)))
    }
    fn create(&self, login: &str, password: &str) -> Result<()> {
        let mut command = if let Some(id) = &self.container {
            ensure!(
                !id.is_empty() && !id.starts_with('-'),
                "неверное имя контейнера"
            );
            let mut cmd = Command::new(&self.engine);
            cmd.args([
                "exec",
                "-i",
                "-e",
                "MAGIC_RUST_CHARS_DSN=host=/var/run/postgresql user=magic dbname=magic_classic",
                id,
                "classic-passport-account",
            ]);
            cmd
        } else {
            Command::new("classic-passport-account")
        };
        let mut child = command
            .args(["add", login])
            .env_remove("MAGIC_PASSWORD")
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .spawn()
            .context("не удалось запустить утилиту регистрации")?;
        let sent = writeln!(child.stdin.take().context("нет stdin")?, "{password}");
        let status = child.wait()?;
        sent?;
        ensure!(
            status.success(),
            "не удалось завести {login}, запись в списке не менялась"
        );
        Ok(())
    }
}
pub fn run(args: &[String], config: &Value) -> Result<()> {
    let opts = Register::try_parse_from(
        std::iter::once("register").chain(args.iter().map(String::as_str)),
    )?;
    let logins = opts.logins()?;
    if opts.dry {
        for login in logins {
            println!("{login}");
        }
        return Ok(());
    }
    let password = opts
        .password
        .clone()
        .or_else(|| std::env::var("MAGIC_PASSWORD").ok())
        .context("задайте MAGIC_PASSWORD")?;
    ensure!(
        !password.is_empty()
            && password.trim() == password
            && !password.contains(['\n', '\r'])
            && !password.contains(" #"),
        "пароль несовместим с форматом accounts.txt"
    );
    let pause = Duration::try_from_secs_f64(opts.pause).context("некорректная пауза")?;
    let path = accounts::path(config);
    let mut records = accounts::read(&path)?;
    let mut created = 0;
    for login in logins {
        if accounts::parse(&records).iter().any(|(l, _)| l == &login) {
            continue;
        }
        if created > 0 {
            std::thread::sleep(pause);
        }
        opts.create(&login, &password)?;
        if !records.ends_with('\n') {
            records.push('\n');
        }
        records.push_str(&format!("{login}:{password}\n"));
        accounts::save(&path, &records)?;
        created += 1;
        println!("{login} создан");
    }
    println!("Создано аккаунтов: {created}");
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn range_and_overflow() {
        let mut opts =
            Register::try_parse_from(["register", "--from", "7", "--count", "2"]).unwrap();
        assert_eq!(
            opts.logins().unwrap().collect::<Vec<_>>(),
            ["mwb7@game.com", "mwb8@game.com"]
        );
        opts.from = u32::MAX;
        assert!(opts.logins().is_err());
    }
}
