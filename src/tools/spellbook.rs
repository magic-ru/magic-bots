//! Восстановление книги способностей из локальной базы Magic Classic.
use clap::Parser;
use rusqlite::{Connection, params};
use serde_json::{Value, json};
use std::path::PathBuf;
#[derive(Parser)]
#[command(name = "spellbook")]
struct Args {
    /// Необязательный снимок каталога для старых миров.
    #[arg(long)]
    db: Option<PathBuf>,
    #[arg(long)]
    login: Option<String>,
    #[arg(long)]
    all: bool,
}
const RACE: &[(&str, i64)] = &[
    ("human", 1197),
    ("cat", 1194),
    ("necromonger", 1196),
    ("devolar", 1195),
];
pub fn run(args: &[String], config: &Value) -> anyhow::Result<()> {
    let a =
        Args::try_parse_from(std::iter::once("spellbook".to_owned()).chain(args.iter().cloned()))?;
    anyhow::ensure!(a.login.is_some() || a.all, "нужен --login или --all");
    let pairs = if let Some(l) = a.login {
        let all = crate::accounts::parse(&crate::accounts::read(&crate::accounts::path(config))?);
        vec![
            all.into_iter()
                .find(|(n, _)| n == &l)
                .ok_or_else(|| anyhow::anyhow!("нет пароля для логина в accounts.txt"))?,
        ]
    } else {
        crate::accounts::parse(&crate::accounts::read(&crate::accounts::path(config))?)
    };
    anyhow::ensure!(!pairs.is_empty(), "список аккаунтов пуст");
    for (login, password) in pairs {
        let rows = ask(config, &login, &password, a.db.as_ref())?;
        anyhow::ensure!(
            login
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '-' | '.' | '@'))
                && !login.contains(".."),
            "логин нельзя использовать как имя файла"
        );
        let dir = PathBuf::from("spells");
        std::fs::create_dir_all(&dir)?;
        let path = dir.join(format!("{login}.json"));
        crate::accounts::atomic_write(&path, &serde_json::to_string(&rows)?)?;
        println!("{login}: {} способностей -> {}", rows.len(), path.display());
    }
    Ok(())
}
fn ask(
    config: &Value,
    login: &str,
    password: &str,
    db: Option<&PathBuf>,
) -> anyhow::Result<Vec<Value>> {
    let g = &config["game"];
    let mut c = crate::client::Client::connect(
        g["host"].as_str().unwrap_or("127.0.0.1"),
        g["port"].as_u64().unwrap_or(4443) as u16,
        login,
        password,
        g["char"].as_u64().unwrap_or(0) as usize,
    )?;
    if let Some(path) = db {
        return collect(
            path,
            c.state["char"]["class"].as_str().unwrap_or(""),
            crate::num(&c.state["stats"]["level"]),
            c.state["char"]["race"].as_str().unwrap_or(""),
        );
    }
    c.request("GETSPELLBOOK", json!({}))?;
    let rows = c.state["abilities"]
        .as_array()
        .filter(|a| !a.is_empty())
        .ok_or_else(|| anyhow::anyhow!("пустая книга, сохранённый файл оставлен без изменений"))?;
    Ok(rows.clone())
}
fn collect(db: &PathBuf, class: &str, level: i64, race: &str) -> anyhow::Result<Vec<Value>> {
    anyhow::ensure!(
        ["warrior", "shaman", "diversant", "mage"].contains(&class),
        "неизвестный класс"
    );
    let conn = Connection::open_with_flags(db, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    let mut known = std::collections::HashMap::<String, Value>::new();
    let mut stmt = conn.prepare("select ability_id, name, attributes from abilities")?;
    let rows = stmt.query_map([], |r| {
        Ok((
            r.get::<_, i64>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, Option<String>>(2)?,
        ))
    })?;
    for row in rows {
        let (id, name, attrs) = row?;
        let mut v: Value =
            serde_json::from_str(attrs.as_deref().unwrap_or("{}")).unwrap_or(json!({}));
        if !v.is_object() {
            v = json!({})
        }
        if v["name"].is_null() {
            v["name"] = json!(name);
        }
        v["ability_id"] = json!(id.to_string());
        known.insert(id.to_string(), v);
    }
    let mut out = Vec::new();
    if let Some(id) = RACE
        .iter()
        .find(|(r, _)| *r == race)
        .map(|(_, id)| id.to_string())
        && let Some(v) = known.get(&id)
    {
        out.push(v.clone());
    }
    let mut stmt = conn.prepare(
        "select ability_id, req_level, attributes from class_abilities where char_class = ?1",
    )?;
    let rows = stmt.query_map(params![class], |r| {
        Ok((
            r.get::<_, i64>(0)?,
            r.get::<_, Option<i64>>(1)?,
            r.get::<_, Option<String>>(2)?,
        ))
    })?;
    for row in rows {
        let (id, req, attrs) = row?;
        if req.unwrap_or(0) > level {
            continue;
        }
        if let Some(base) = known.get(&id.to_string()) {
            let mut v = base.clone();
            let extra: Value =
                serde_json::from_str(attrs.as_deref().unwrap_or("{}")).unwrap_or(json!({}));
            if !extra["slot"].is_null() {
                v["slot_id"] = extra["slot"].clone()
            }
            out.push(v)
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn race_ids_match_client() {
        assert_eq!(RACE.iter().find(|x| x.0 == "devolar").unwrap().1, 1195);
    }
    #[test]
    fn collects_local_mock_database_by_level_and_race() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("mock.db");
        let c = Connection::open(&p).unwrap();
        c.execute_batch("create table abilities(ability_id integer,name text,attributes text); create table class_abilities(ability_id integer,req_level integer,attributes text,char_class text); insert into abilities values(1195,'racial','{}'),(7,'spell','{}'); insert into class_abilities values(7,3,'{\"slot\":2}','mage');").unwrap();
        drop(c);
        let rows = collect(&p, "mage", 2, "devolar").unwrap();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0]["ability_id"], "1195");
        let rows = collect(&p, "mage", 3, "devolar").unwrap();
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[1]["slot_id"], 2);
    }
}
