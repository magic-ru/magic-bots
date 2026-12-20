use anyhow::{Context, Result};
use rand::Rng;
use serde_json::{Value, json};
use std::{fs, path::Path};
const MAX_TIMEOUT_SECS: f64 = 9_223_372_036.0;

pub fn defaults() -> Value {
    json!({"web":{"host":"127.0.0.1","port":8080,"token":""},"game":{"host":"127.0.0.1","port":4443,"char":0},"accounts":"accounts.txt","humanize":crate::human::defaults(),"skip":[],"autostart":false,"minutes":0,"start_pause":1.5,"squads":[{"count":3,"do":{"arena":{}}},{"count":6,"do":{"wander":{},"arena":{}}}]})
}
pub fn human() -> Value {
    json!({"defaults":crate::human::defaults(),"labels":crate::human::labels()})
}
pub fn merge(base: &mut Value, patch: &Value) {
    if let (Some(b), Some(p)) = (base.as_object_mut(), patch.as_object()) {
        for (k, v) in p {
            if b.get(k).is_some_and(Value::is_object) && v.is_object() {
                merge(b.get_mut(k).unwrap(), v);
            } else {
                b.insert(k.clone(), v.clone());
            }
        }
    }
}
pub fn load(path: &Path) -> Result<Value> {
    let mut config = defaults();
    let saved = match fs::read(path) {
        Ok(bytes) => serde_json::from_slice::<Value>(&bytes)
            .with_context(|| format!("{} не читается", path.display()))?,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => json!({}),
        Err(e) => return Err(e).with_context(|| format!("{} не читается", path.display())),
    };
    if !saved.is_object() {
        anyhow::bail!("{} должен содержать объект JSON", path.display());
    }
    merge(&mut config, &saved);
    if config["web"]["token"].as_str().unwrap_or("").is_empty() {
        config["web"]["token"] = Value::String(
            rand::thread_rng()
                .r#gen::<[u8; 16]>()
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect(),
        );
        save(path, &config)?;
    }
    validate(&config)?;
    Ok(config)
}
pub fn save(path: &Path, config: &Value) -> Result<()> {
    let mut s = serde_json::to_string_pretty(config)?;
    s.push('\n');
    super::accounts::atomic_write(path, &s)
}

pub fn kinds() -> Value {
    json!([
     {"key":"fight","name":"бой","defaults":{"retreat":true,"retries":2,"hold":8.0},"labels":{"retreat":"уходить из мирового боя, если записан на арену","retries":"сколько раз пробовать уйти","hold":"сколько держать расстановку, дожидаясь своих, сек"},"optional":false},
     {"key":"arena","name":"арена","defaults":{"any_level":false,"span":1,"tourney":null,"humans":1,"retry":5.0},"labels":{"any_level":"годится любая арена, даже общая","span":"насколько широкой может быть вилка уровней","tourney":"только эта арена, номером","humans":"мест под живых игроков","retry":"как часто пробовать записаться, сек"},"optional":true},
     {"key":"dungeon","name":"данж","defaults":{"world":"noob_dungeon","size":4,"invite":true,"levels":[4,8],"hp_ready":100,"snack":"Шоколадный батончик","wait_mates":60.0,"lead":false,"boss":true,"minutes":40,"again":0.0},"labels":{"world":"какое подземелье","size":"сколько человек идёт (1 — в одиночку, 2-5 — группой)","invite":"звать попутчиков самому","levels":"кому по силам: уровень от и до","hp_ready":"с каким здоровьем идти дальше, % от полного","snack":"что съесть вместо отдыха","wait_mates":"сколько ждать товарищей в комнате, сек","lead":"лезть в драку первым, не дожидаясь лидера","boss":"нападать на босса самим","minutes":"сколько ходить, прежде чем выйти","again":"пауза между походами, сек"},"optional":true},
     {"key":"wander","name":"прогулка","defaults":{"pause":[8.0,20.0],"spread":3,"roam":true},"labels":{"pause":"пауза между делами, сек: от и до","spread":"до скольких переходов на расселении","roam":"уходить в соседние локации"},"optional":true}
    ])
}

pub fn activity_options(wanted: &Value) -> Value {
    let mut result = json!({"fight":{}});
    if let Some(obj) = wanted.as_object() {
        for (k, v) in obj {
            result[k] = v.clone();
        }
    } else if let Some(arr) = wanted.as_array() {
        for k in arr.iter().filter_map(Value::as_str) {
            result[k] = json!({});
        }
    }
    let mut defs = serde_json::Map::new();
    for item in kinds().as_array().unwrap() {
        defs.insert(
            item["key"].as_str().unwrap().into(),
            item["defaults"].clone(),
        );
    }
    let mut merged = json!({});
    for (k, v) in result.as_object().unwrap() {
        let mut d = defs.get(k).cloned().unwrap_or_else(|| json!({}));
        if v.is_object() {
            merge(&mut d, v);
        }
        merged[k] = d;
    }
    merged
}

pub fn validate(config: &Value) -> Result<()> {
    for name in ["web", "game", "humanize"] {
        if !config.get(name).is_none_or(Value::is_object) && !config[name].is_null() {
            anyhow::bail!("раздел «{name}» должен быть объектом JSON");
        }
    }
    for name in ["web", "game"] {
        let section = &config[name];
        if !section["host"].is_null() && !section["host"].is_string() {
            anyhow::bail!("адрес «{name}» должен быть строкой");
        }
        if !section["token"].is_null() && !section["token"].is_string() && name == "web" {
            anyhow::bail!("ключ панели должен быть строкой");
        }
        if !section["port"].is_null() && section["port"] != "" {
            whole_number(&section["port"], &format!("{name}.port"), 0.0, 65535.0)?;
        }
    }
    let game = &config["game"];
    if !game["char"].is_null() && game["char"] != "" {
        whole_number(&game["char"], "game.char", -1.0, f64::MAX)?;
    }
    if !config["accounts"].is_null() && !config["accounts"].is_string() {
        anyhow::bail!("путь к списку аккаунтов должен быть строкой");
    }
    if !config["skip"].is_null()
        && !config["skip"]
            .as_array()
            .is_some_and(|xs| xs.iter().all(Value::is_string))
    {
        anyhow::bail!("пропускаемые аккаунты должны быть списком логинов");
    }
    if !config["autostart"].is_boolean() {
        anyhow::bail!("автозапуск должен быть включён или выключен");
    }
    check_minutes(&config["minutes"])?;
    if !config["start_pause"].is_null() && config["start_pause"] != "" {
        let n = finite_number(&config["start_pause"], "start_pause")?;
        if n < 0.0 || n > MAX_TIMEOUT_SECS {
            anyhow::bail!("неверная пауза между запусками в секундах");
        }
    }
    check_human(&config["humanize"])?;
    let squads = config["squads"]
        .as_array()
        .context("составы должны быть списком")?;
    if squads.is_empty() {
        anyhow::bail!("в настройках нет ни одного состава");
    }
    for (i, s) in squads.iter().enumerate() {
        if !s.is_object() {
            anyhow::bail!("состав {} должен быть объектом JSON", i + 1);
        }
        if !s["count"].is_null() && s["count"] != "" {
            whole_number(&s["count"], "count", 0.0, f64::MAX)
                .map_err(|e| anyhow::anyhow!("состав {}: {e}", i + 1))?;
        }
        check_minutes(&s["minutes"]).map_err(|e| anyhow::anyhow!("состав {}: {e}", i + 1))?;
        let wanted = s.get("do").unwrap_or(&Value::Null);
        if !wanted.is_null() && !wanted.is_object() && !wanted.is_array() {
            anyhow::bail!("занятия должны быть списком имён или объектом настроек");
        }
        if let Some(items) = wanted.as_array() {
            if items.iter().any(|x| !x.is_string()) {
                anyhow::bail!("занятия должны быть списком имён или объектом настроек");
            }
        }
        if let Some(obj) = wanted.as_object() {
            if obj.values().any(|x| !x.is_null() && !x.is_object()) {
                anyhow::bail!("занятию нужен объект настроек");
            }
        }
        let choices = activity_options(wanted);
        for k in choices.as_object().into_iter().flat_map(|x| x.keys()) {
            if !kinds().as_array().unwrap().iter().any(|x| x["key"] == *k) {
                anyhow::bail!("занятий с таким именем нет: {k}");
            }
        }
        check_activity_options(&choices).map_err(|e| anyhow::anyhow!("состав {}: {e}", i + 1))?;
    }
    Ok(())
}

fn finite_number(v: &Value, field: &str) -> Result<f64> {
    let n = if let Some(n) = v.as_f64() {
        n
    } else if let Some(s) = v.as_str() {
        s.parse::<f64>().unwrap_or(f64::NAN)
    } else {
        f64::NAN
    };
    if !n.is_finite() {
        anyhow::bail!("неверное число в поле «{field}»");
    }
    Ok(n)
}
fn whole_number(v: &Value, field: &str, min: f64, max: f64) -> Result<i64> {
    let n = finite_number(v, field)?;
    if v.is_boolean() || n.fract() != 0.0 || n < min || n > max || n > i64::MAX as f64 {
        anyhow::bail!("неверное число в поле «{field}»");
    }
    Ok(n as i64)
}
fn check_minutes(v: &Value) -> Result<()> {
    if v.is_null() || v == "" {
        return Ok(());
    }
    let n = whole_number(v, "minutes", 0.0, i64::MAX as f64)?;
    if !(n as f64 * 60.0).is_finite() {
        anyhow::bail!("длительность должна быть целым числом минут от нуля");
    }
    Ok(())
}
fn check_human(v: &Value) -> Result<()> {
    let mut opts = crate::human::defaults();
    if !v.is_null() {
        if !v.is_object() {
            anyhow::bail!("раздел «humanize» должен быть объектом JSON");
        }
        merge(&mut opts, v);
    }
    for (key, value) in opts.as_object().unwrap() {
        let field = format!("humanize.{key}");
        if key == "on" || key == "chat" {
            if !value.is_boolean() {
                anyhow::bail!("поле «{field}» должно быть переключателем");
            }
            continue;
        }
        let endpoints: Vec<&Value> = if let Some(a) = value.as_array() {
            a.iter().collect()
        } else {
            vec![value]
        };
        if !value.is_number() && !value.is_array() {
            anyhow::bail!("поле «{field}» должно быть интервалом или числом");
        }
        for item in endpoints {
            let n = if item.is_null() || item == "" {
                0.0
            } else {
                finite_number(item, &field)?
            };
            if n < 0.0 || n > MAX_TIMEOUT_SECS * 1000.0 {
                anyhow::bail!("неверное число в поле «{field}»");
            }
        }
    }
    Ok(())
}
fn check_activity_options(options: &Value) -> Result<()> {
    for kind in kinds().as_array().unwrap() {
        let key = kind["key"].as_str().unwrap();
        let Some(opts) = options.get(key).and_then(Value::as_object) else {
            continue;
        };
        let defs = kind["defaults"].as_object().unwrap();
        for (name, value) in opts {
            let Some(default) = defs.get(name) else {
                anyhow::bail!("неизвестное поле «{key}.{name}»");
            };
            let field = format!("{key}.{name}");
            if default.is_boolean() {
                if !value.is_boolean() {
                    anyhow::bail!("поле «{field}» должно быть переключателем");
                }
            } else if name == "levels" {
                if value.is_null() {
                    continue;
                }
                let a = value
                    .as_array()
                    .context("уровни подземелья должны быть парой границ")?;
                if a.len() > 2 {
                    anyhow::bail!("уровни подземелья должны быть парой границ");
                }
                let ns = a
                    .iter()
                    .map(|x| whole_number(x, &field, 0.0, f64::MAX))
                    .collect::<Result<Vec<_>>>()?;
                if ns.len() == 2 && ns[1] != 0 && ns[0] > ns[1] {
                    anyhow::bail!("уровни подземелья заданы в обратном порядке");
                }
            } else if name == "pause" {
                let a = value
                    .as_array()
                    .context("пауза прогулки должна быть парой чисел")?;
                if a.len() != 2 {
                    anyhow::bail!("пауза прогулки должна быть парой чисел");
                }
                for x in a {
                    let n = finite_number(x, &field)?;
                    if n < 0.0 {
                        anyhow::bail!("неверное число в поле «{field}»");
                    }
                }
            } else if default.is_number() {
                if default.is_i64() {
                    whole_number(value, &field, 0.0, f64::MAX)?;
                } else {
                    let n = finite_number(value, &field)?;
                    if n < 0.0 {
                        anyhow::bail!("неверное число в поле «{field}»");
                    }
                }
            } else if default.is_string() && !value.is_null() && !value.is_string() {
                anyhow::bail!("поле «{field}» должно быть строкой");
            } else if default.is_null() && !value.is_null() && !value.is_string() && !value.is_i64()
            {
                anyhow::bail!("поле «{field}» должно быть идентификатором");
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn defaults_use_local_game_and_do_not_autostart() {
        let d = defaults();
        assert_eq!(d["web"]["host"], "127.0.0.1");
        assert_eq!(d["game"]["host"], "127.0.0.1");
        assert_eq!(d["game"]["port"], 4443);
        assert_eq!(d["autostart"], false);
    }
    #[test]
    fn load_merges_and_keeps_saved_local_values() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("config.json");
        fs::write(
            &p,
            r#"{"game":{"host":"localhost","port":4444},"autostart":true,"web":{"token":"saved"}}"#,
        )
        .unwrap();
        let c = load(&p).unwrap();
        assert_eq!(c["game"]["host"], "localhost");
        assert_eq!(c["game"]["port"], 4444);
        assert_eq!(c["autostart"], true);
        assert_eq!(c["web"]["token"], "saved");
    }
    #[test]
    fn rejects_invalid_timeout_and_activity_values() {
        let mut c = defaults();
        c["humanize"]["think"] = json!([-1, 2]);
        assert!(validate(&c).is_err());
        let mut c = defaults();
        c["squads"][0]["do"]["wander"] = json!({"pause":[1]});
        assert!(validate(&c).is_err());
    }
}
