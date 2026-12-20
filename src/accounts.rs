use anyhow::{Context, Result};
use serde_json::Value;
use std::{
    fs,
    path::{Path, PathBuf},
};

pub const ACCOUNTS_FILE: &str = "accounts.txt";
const SAMPLE: &str = "# по строке на бота: логин или логин:пароль\n# пароль не указан - считается, что он совпадает с логином\n# после « #» можно писать заметку, на вход она не идёт\n\n# mwb1@game.com:слово  # этот одет\n# test3\n";

pub fn parse(text: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for raw in text.split('\n') {
        let line = raw.split_once(" #").map_or(raw, |(s, _)| s).trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let (login, password) = line.split_once(':').unwrap_or((line, ""));
        let login = login.trim();
        if !login.is_empty()
            && !login.chars().any(char::is_whitespace)
            && !out.iter().any(|(n, _)| n == login)
        {
            out.push((login.to_string(), password.trim().to_string()));
            if out.last().is_some_and(|(_, p)| p.is_empty()) {
                out.last_mut().unwrap().1 = login.to_string();
            }
        }
    }
    out
}

pub fn read(path: &Path) -> Result<String> {
    match fs::read_to_string(path) {
        Ok(s) => Ok(s),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            if let Some(parent) = path.parent() {
                fs::create_dir_all(parent)?;
            }
            let mut sample = tempfile::NamedTempFile::new_in(
                path.parent()
                    .filter(|p| !p.as_os_str().is_empty())
                    .unwrap_or(Path::new(".")),
            )?;
            std::io::Write::write_all(&mut sample, SAMPLE.as_bytes())?;
            match sample.persist_noclobber(path) {
                Ok(_) => Ok(SAMPLE.to_string()),
                Err(e) if e.error.kind() == std::io::ErrorKind::AlreadyExists => {
                    fs::read_to_string(path).context("не прочитать список аккаунтов")
                }
                Err(e) => Err(e.into()),
            }
        }
        Err(e) => Err(e.into()),
    }
}

pub fn save(path: &Path, text: &str) -> Result<()> {
    let mut lines = Vec::new();
    let mut logins = std::collections::HashSet::new();
    for (i, raw) in text.lines().enumerate() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            lines.push(line.to_string());
            continue;
        }
        let login = line
            .split_once(" #")
            .map_or(line, |(s, _)| s)
            .split(':')
            .next()
            .unwrap_or("")
            .trim();
        if login.is_empty() {
            anyhow::bail!("строка {}: не разобрать логин", i + 1);
        }
        if login.chars().any(char::is_whitespace) {
            anyhow::bail!("строка {}: в логине пробел", i + 1);
        }
        logins.insert(login.to_owned());
        lines.push(line.to_owned());
    }
    let output = if lines.is_empty() {
        String::new()
    } else {
        format!("{}\n", lines.join("\n"))
    };
    atomic_write(path, &output)?;
    Ok(())
}

pub fn path(config: &Value) -> PathBuf {
    config
        .get("accounts")
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .unwrap_or(ACCOUNTS_FILE)
        .into()
}

pub(crate) fn atomic_write(path: &Path, text: &str) -> Result<()> {
    let parent = path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    fs::create_dir_all(parent)?;
    let mut tmp = tempfile::NamedTempFile::new_in(parent)?;
    use std::io::Write;
    tmp.write_all(text.as_bytes())?;
    tmp.as_file().sync_all()?;

    tmp.persist(path)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn parses_comments_defaults_and_first_duplicate() {
        assert_eq!(
            parse("a\na:second\nb:p # note\n# off\n bad login:x"),
            vec![("a".into(), "a".into()), ("b".into(), "p".into())]
        );
    }
    #[test]
    fn saves_and_reads_exact_text() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("accounts.txt");
        save(&p, "a:p # note\n# disabled").unwrap();
        assert_eq!(read(&p).unwrap(), "a:p # note\n# disabled\n");
        assert_eq!(parse(&read(&p).unwrap()).len(), 1);
    }
}
