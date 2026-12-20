//! Управление персонажами аккаунтов локального сервера.
use clap::Parser;
use serde_json::{Value, json};
use std::time::Duration;

#[derive(Parser, Debug)]
#[command(name = "chars", about = "Персонажи игровых аккаунтов")]
struct Args {
    #[arg(long)]
    create: bool,
    #[arg(long, requires = "confirm_force")]
    force: bool,
    #[arg(long, requires = "force")]
    confirm_force: bool,
    #[arg(long)]
    names: Option<String>,
    #[arg(long,default_value="human",value_parser=["human","clan"])]
    style: String,
    #[arg(long, default_value_t = 3.0)]
    pause: f64,
    #[arg(long)]
    verify: bool,
}
pub fn run(args: &[String], config: &Value) -> anyhow::Result<()> {
    let a = Args::try_parse_from(std::iter::once("chars".to_owned()).chain(args.iter().cloned()))?;

    let pairs = crate::accounts::parse(&crate::accounts::read(&crate::accounts::path(config))?);
    anyhow::ensure!(!pairs.is_empty(), "список аккаунтов пуст");
    let names = a
        .names
        .as_deref()
        .map(|s| {
            s.split(',')
                .map(str::trim)
                .map(str::to_owned)
                .collect::<Vec<_>>()
        })
        .unwrap_or_default();
    let mut used = Vec::new();
    let mut failures = 0;
    for (i, (login, password)) in pairs.iter().enumerate() {
        let name = names
            .get(i)
            .filter(|s| !s.is_empty())
            .cloned()
            .unwrap_or_else(|| super::looks::name_for(i, &used));
        used.push(name.clone());
        let face = super::looks::look(i, &a.style);
        let result = handle(config, login, password, &name, &face, a.create, a.force)
            .unwrap_or_else(|e| {
                failures += 1;
                format!("ошибка: {e}")
            });
        println!("{login}: {result}");
        if i + 1 < pairs.len() && a.pause > 0.0 {
            std::thread::sleep(Duration::from_secs_f64(a.pause.min(60.0)));
        }
    }
    if a.verify {
        println!("\nпроверка персонажей:");
        for (login, password) in &pairs {
            match list(config, login, password) {
                Ok(rows) => println!("{login}: {} персонажей", rows.len()),
                Err(e) => {
                    failures += 1;
                    println!("{login}: ошибка: {e}");
                }
            }
        }
    }
    anyhow::ensure!(failures == 0, "неудачных операций: {failures}");
    Ok(())
}
fn handle(
    config: &Value,
    login: &str,
    password: &str,
    name: &str,
    face: &Value,
    create: bool,
    force: bool,
) -> anyhow::Result<String> {
    let g = &config["game"];
    let host = g["host"].as_str().unwrap_or("127.0.0.1");
    let port = g["port"].as_u64().unwrap_or(4443) as u16;
    let mut c = crate::net::Connection::connect(host, port)?;
    let _ = talk(&mut c, "HELLO", json!({"caller":""}))?;
    let _ = talk(
        &mut c,
        "LOGIN",
        json!({"login":login,"auth":password,"errorHandler":"LoginErrorHandler","foo":format!("{}",rand::random::<f64>()),"rid":"","cache":0}),
    )?;
    let chars = talk(&mut c, "CHARLIST", json!({"errorHandler":"ErrorHandler"}))?
        .unwrap_or(json!({}))["chars"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    if !chars.is_empty() && !force {
        return Ok(format!(
            "уже есть: {}",
            chars[0]["name"].as_str().unwrap_or("?")
        ));
    }
    if !create && !force {
        return Ok("свободен, можно создавать (--create)".into());
    }
    if let Some(ch) = chars.first() {
        let _ = talk(
            &mut c,
            "CHARDELETE",
            json!({"id":ch["id"],"errorHandler":"CharDeleteErrorHandler"}),
        )?;
    }
    let made=talk(&mut c,"CHARCREATE",json!({"race":face["race"],"gender":face["gender"],"class":face["class"],"name":name,"misc":{"hair_color":face["hair"],"cloth_color":face["cloth"],"skin_color":face["skin"],"features":[1]},"errorHandler":"CharCreateErrorHandler"}))?.unwrap_or(json!({}));
    let id = made["char"]["id"].clone();
    anyhow::ensure!(!id.is_null(), "сервер не подтвердил создание");
    let selected = talk(
        &mut c,
        "CHARSELECT",
        json!({"id":id,"errorHandler":"CharSelectErrorHandler"}),
    )?
    .unwrap_or(json!({}));
    if selected["noob"] == true || crate::num(&selected["noob"]) > 0 {
        let _ = talk(
            &mut c,
            "CUSTOMIZE",
            json!({"misc":{"hair_color":face["hair"],"cloth_color":face["cloth"],"skin_color":face["skin"]},"name":name,"race":face["race"],"class":face["class"],"gender":face["gender"]}),
        )?;
        let _ = talk(&mut c, "SEARCHPERSON", json!({"name_mask":name}))?;
    }
    Ok(format!("создан {}: {}", crate::text(&id), name))
}
fn list(config: &Value, login: &str, password: &str) -> anyhow::Result<Vec<Value>> {
    let g = &config["game"];
    let mut c = crate::net::Connection::connect(
        g["host"].as_str().unwrap_or("127.0.0.1"),
        g["port"].as_u64().unwrap_or(4443) as u16,
    )?;
    talk(&mut c, "HELLO", json!({"caller":""}))?;
    talk(
        &mut c,
        "LOGIN",
        json!({"login":login,"auth":password,"errorHandler":"LoginErrorHandler","foo":format!("{}",rand::random::<f64>()),"rid":"","cache":0}),
    )?;
    let p = talk(&mut c, "CHARLIST", json!({"errorHandler":"ErrorHandler"}))?.unwrap_or(json!({}));
    Ok(p["chars"].as_array().cloned().unwrap_or_default())
}
fn talk(c: &mut crate::net::Connection, kind: &str, body: Value) -> anyhow::Result<Option<Value>> {
    c.send(kind, &body, None)?;
    for _ in 0..30 {
        if let Some(v) = c.recv(Duration::from_secs(1))? {
            if v["type"] == "ERROR" {
                anyhow::bail!(
                    "сервер отклонил {kind}: {}",
                    v["text"]
                        .as_str()
                        .or_else(|| v["error"].as_str())
                        .unwrap_or("ошибка")
                );
            }
            if v["type"] == kind {
                return Ok(Some(v));
            }
        }
    }
    anyhow::bail!("нет ответа на {kind}")
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn force_requires_confirmation() {
        assert!(Args::try_parse_from(["chars", "--force"]).is_err());
        let a = Args::try_parse_from(["chars", "--force", "--confirm-force"]).unwrap();
        assert!(a.force && a.confirm_force);
    }
}
