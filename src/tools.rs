//! Команды администрирования и проверки игрового клиента.
mod atlas_export;
mod chars;
mod looks;
mod probe;
mod register;
mod scout;
mod spellbook;
use serde_json::Value;

pub fn run(args: &[String], config: &Value) -> crate::Result<()> {
    let Some(tool) = args.first().map(String::as_str) else {
        anyhow::bail!(
            "укажите инструмент: register, chars, spellbook, probe, scout, atlas или protocol"
        );
    };
    match tool {
        "register" => register::run(&args[1..], config),
        "chars" => chars::run(&args[1..], config),
        "probe" => probe::run(&args[1..], config),
        "scout" => scout::run(&args[1..], config),
        "spellbook" => spellbook::run(&args[1..], config),
        "atlas" if args.get(1).is_some_and(|s| s.starts_with("-")) => {
            atlas_export::run(&args[1..], config)
        }
        "atlas" => atlas(args.get(1).map(String::as_str)),
        "protocol" => protocol(args.get(1).map(String::as_str)),
        other => anyhow::bail!("неизвестный инструмент: {other}"),
    }
}

fn atlas(room: Option<&str>) -> crate::Result<()> {
    let data: Value = serde_json::from_str(include_str!("../atlas.json"))?;
    let rooms = data["rooms"]
        .as_object()
        .ok_or_else(|| anyhow::anyhow!("встроенная карта повреждена"))?;
    if let Some(id) = room {
        let found = rooms
            .get(id)
            .ok_or_else(|| anyhow::anyhow!("комната {id} не найдена в карте"))?;
        println!("{}", serde_json::to_string_pretty(found)?);
    } else {
        let gates = rooms
            .values()
            .map(|r| r["gates"].as_array().map_or(0, Vec::len))
            .sum::<usize>();
        let exits = rooms
            .values()
            .map(|r| r["exits"].as_array().map_or(0, Vec::len))
            .sum::<usize>();
        println!(
            "Карта мира: {} комнат, {} переходов, {} входов в инстансы",
            rooms.len(),
            exits,
            gates
        );
        println!(
            "Подземелья: {}",
            data["dungeons"].as_object().map_or(0, |d| d.len())
        );
        println!("Укажите ID комнаты, чтобы показать её переходы и входы.");
    }
    Ok(())
}

fn protocol(command: Option<&str>) -> crate::Result<()> {
    let catalog: Value = serde_json::from_str(include_str!("protocol.json"))?;
    let result = match command {
        Some(name) => catalog["details"]
            .get(name)
            .ok_or_else(|| anyhow::anyhow!("неизвестная команда протокола: {name}"))?,
        None => &catalog["index"],
    };
    println!("{}", serde_json::to_string_pretty(result)?);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn protocol_catalog_contains_core_commands_and_marks_reads() {
        let catalog: Value = serde_json::from_str(include_str!("protocol.json")).unwrap();
        let commands = &catalog["details"];
        assert_eq!(commands["GETROOM"]["read_only"], true);
        assert_eq!(commands["CHARCREATE"]["read_only"], false);
        assert!(
            commands["CHARMOVE"]["required"]
                .as_array()
                .unwrap()
                .iter()
                .any(|k| k == "path")
        );
    }

    #[test]
    fn embedded_atlas_has_rooms_and_dungeons() {
        let map: Value = serde_json::from_str(include_str!("../atlas.json")).unwrap();
        assert!(map["rooms"].as_object().is_some_and(|v| !v.is_empty()));
        assert!(map["dungeons"].is_object());
    }
}
