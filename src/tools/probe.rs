//! Локальная диагностика игрового сервера.
use clap::Parser;
use serde_json::{Value, json};
use std::time::Duration;

#[derive(Parser)]
#[command(name = "probe", disable_help_subcommand = true)]
struct Args {
    #[arg(long, value_name = "ЛОГИН")]
    account: Option<String>,
}

pub fn run(args: &[String], config: &Value) -> anyhow::Result<()> {
    let a = Args::try_parse_from(std::iter::once("probe".to_owned()).chain(args.iter().cloned()))?;
    let game = config.get("game").unwrap_or(&Value::Null);
    let host = game["host"]
        .as_str()
        .filter(|s| !s.is_empty())
        .unwrap_or("127.0.0.1");
    let port = game["port"].as_u64().unwrap_or(4443);
    anyhow::ensure!(
        (1..=65535).contains(&port),
        "Настройки — не удалось прочитать конфигурацию проверки"
    );
    if let Some(login) = a.account {
        let account_path = config
            .get("accounts")
            .and_then(Value::as_str)
            .unwrap_or(crate::accounts::ACCOUNTS_FILE);
        let pass =
            crate::accounts::parse(&std::fs::read_to_string(account_path).unwrap_or_default())
                .into_iter()
                .find(|(name, _)| name == &login)
                .map(|(_, p)| p);
        let skipped = config["skip"]
            .as_array()
            .is_some_and(|v| v.iter().any(|x| x.as_str() == Some(&login)));
        let Some(password) = pass.filter(|_| !skipped && !login.is_empty()) else {
            anyhow::bail!("Аккаунт — отсутствует в активном списке ботов")
        };
        let mut c = crate::client::Client::connect(
            host,
            port as u16,
            &login,
            &password,
            game["char"].as_u64().unwrap_or(0) as usize,
        )
        .map_err(|e| anyhow::anyhow!("Подключение — {}", safe_error(&e)))?;
        let result = (|| -> anyhow::Result<()> {
            c.request("GETROOM", json!({}))
                .map_err(|e| anyhow::anyhow!("GETROOM — {}", safe_error(&e)))?;
            let info = c
                .request("GETCHARINFO", json!({"id":c.state["wire_id"]}))
                .map_err(|e| anyhow::anyhow!("GETCHARINFO — {}", safe_error(&e)))?;
            anyhow::ensure!(
                !info["char"].is_null(),
                "GETCHARINFO — неожиданный формат ответа"
            );
            c.request("CHARPOSITION", json!({}))
                .map_err(|e| anyhow::anyhow!("CHARPOSITION — {}", safe_error(&e)))?;
            anyhow::ensure!(
                crate::state::my_cell(&c.state).is_some(),
                "CHARPOSITION — неожиданный формат ответа"
            );
            c.request("GETSPELLBOOK", json!({}))
                .map_err(|e| anyhow::anyhow!("GETSPELLBOOK — {}", safe_error(&e)))?;
            Ok(())
        })();
        c.close();
        result?;
        for k in [
            "HELLO",
            "LOGIN",
            "CHARLIST",
            "CHARSELECT",
            "GETROOM",
            "GETCHARINFO",
            "CHARPOSITION",
            "GETSPELLBOOK",
        ] {
            println!("{k} — ответ получен");
        }
    } else {
        let mut c = crate::net::Connection::connect(host, port as u16)
            .map_err(|_| anyhow::anyhow!("HELLO — соединение не установлено или прервано"))?;
        let result = (|| -> anyhow::Result<Value> {
            c.send("HELLO", &json!({"caller":""}), None)?;
            let p = c
                .recv(Duration::from_secs(5))?
                .ok_or_else(|| anyhow::anyhow!("timeout"))?;
            anyhow::ensure!(p["type"] == "HELLO", "unexpected reply");
            Ok(p)
        })();
        c.close();
        let p = result.map_err(|e| anyhow::anyhow!("HELLO — {}", safe_error(&e)))?;
        let v = p["version"].as_str().unwrap_or("");
        if !v.is_empty()
            && v.len() <= 32
            && v.split('.')
                .all(|x| !x.is_empty() && x.bytes().all(|b| b.is_ascii_digit()))
        {
            println!("HELLO — версия {v}");
        } else {
            println!("HELLO — ответ получен");
        }
    }
    Ok(())
}
fn safe_error(e: &anyhow::Error) -> &'static str {
    if e.downcast_ref::<std::io::Error>().is_some() {
        "соединение не установлено или прервано"
    } else {
        "сервер не подтвердил запрос"
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn parser_rejects_unknown_arguments() {
        assert!(Args::try_parse_from(["probe", "--command", "LOGIN"]).is_err());
    }
    #[test]
    fn version_output_validation_is_bounded() {
        assert!(
            "0.0.14"
                .split('.')
                .all(|x| x.bytes().all(|b| b.is_ascii_digit()))
        );
        assert!(
            "0.1 secret"
                .split('.')
                .any(|x| !x.bytes().all(|b| b.is_ascii_digit()))
        );
    }
}
