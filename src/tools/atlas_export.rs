//! Export the world atlas from a read-only game database dump.
use anyhow::Context;
use clap::Parser;
use rusqlite::{Connection, OpenFlags, params_from_iter, types::Value as SqlValue};
use serde_json::{Map, Value, json};
use std::{collections::BTreeMap, path::PathBuf};

#[derive(Debug, Parser)]
#[command(name = "atlas-export", about = "Экспорт карты мира из SQLite дампа")]
struct Args {
    #[arg(long, default_value = "../magic_world/real_db.db")]
    db: PathBuf,
    #[arg(long, default_value = "atlas.json")]
    out: PathBuf,
}

const CLASSES: [&str; 6] = [
    "Room::Exit",
    "Room::InstanceEntrance",
    "Room::SoloInstanceEntrance",
    "Room::GroupInstanceEntrance",
    "Room::DungeonIncubator",
    "Room::DungeonBossIncubator",
];

pub fn run(args: &[String], _config: &Value) -> anyhow::Result<()> {
    let parsed = Args::try_parse_from(
        std::iter::once("atlas-export").chain(args.iter().map(String::as_str)),
    )?;
    let rooms = collect(&parsed.db)?;
    let atlas = json!({"rooms": rooms, "dungeons": dungeons(&rooms)});
    let mut output = serde_json::to_string_pretty(&atlas)?;
    output.push('\n');
    std::fs::write(&parsed.out, output)
        .with_context(|| format!("не удалось записать {}", parsed.out.display()))?;
    let exits: usize = rooms
        .values()
        .map(|r| r["exits"].as_array().map_or(0, Vec::len))
        .sum();
    let gates: usize = rooms
        .values()
        .map(|r| r["gates"].as_array().map_or(0, Vec::len))
        .sum();
    let guards: usize = rooms
        .values()
        .map(|r| r["guards"].as_array().map_or(0, Vec::len))
        .sum();
    println!(
        "комнат {}, переходов {}, входов в инстансы {}, стражей {} -> {}",
        rooms.len(),
        exits,
        gates,
        guards,
        parsed.out.display()
    );
    for (world, dungeon) in atlas["dungeons"].as_object().into_iter().flatten() {
        println!(
            "  {:<22} из комнаты {:<5} {}, комнат {}",
            world,
            dungeon["from"],
            dungeon["gate"],
            dungeon["rooms"].as_array().map_or(0, Vec::len)
        );
    }
    Ok(())
}

fn collect(path: &PathBuf) -> anyhow::Result<BTreeMap<String, Value>> {
    let db =
        Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY).with_context(|| {
            format!(
                "базы нет или не удалось открыть только для чтения: {}",
                path.display()
            )
        })?;
    let mut rooms = BTreeMap::new();
    let mut stmt =
        db.prepare("SELECT room_id,name,zone_id,world_id FROM rooms ORDER BY room_id")?;
    for row in stmt.query_map([], |r| {
        Ok((
            r.get::<_, i64>(0)?,
            r.get::<_, Option<String>>(1)?,
            r.get::<_, Option<String>>(2)?,
            r.get::<_, String>(3)?,
        ))
    })? {
        let (id, name, zone, world) = row?;
        rooms.insert(id.to_string(), json!({"name": name.filter(|n| !n.is_empty()).unwrap_or_else(|| id.to_string()), "world": world, "zone": zone.unwrap_or_default(), "exits": [], "gates": [], "guards": []}));
    }
    let marks = std::iter::repeat_n("?", CLASSES.len())
        .collect::<Vec<_>>()
        .join(",");
    let sql = format!(
        "SELECT object_id,room_id,dest_id,class,CAST(attributes AS TEXT) FROM room_objects WHERE class IN ({marks}) ORDER BY room_id,object_id"
    );
    let vals: Vec<SqlValue> = CLASSES
        .iter()
        .map(|s| SqlValue::Text((*s).into()))
        .collect();
    let mut stmt = db.prepare(&sql)?;
    for row in stmt.query_map(params_from_iter(vals), |r| {
        Ok((
            r.get::<_, i64>(0)?,
            r.get::<_, i64>(1)?,
            r.get::<_, Option<i64>>(2)?,
            r.get::<_, String>(3)?,
            r.get::<_, Option<String>>(4)?,
        ))
    })? {
        let (object_id, room_id, dest_id, class, attributes) = row?;
        let Some(room) = rooms.get_mut(&room_id.to_string()) else {
            continue;
        };
        let attr = attributes.as_deref().unwrap_or("{}");
        let data: Value =
            serde_json::from_str(attr).context("повреждён JSON attributes у объекта карты")?;
        let at = data
            .get("coords")
            .and_then(|v| Some(json!([int_value(v.get("x")?)?, int_value(v.get("y")?)?])));
        if class == "Room::DungeonIncubator" || class == "Room::DungeonBossIncubator" {
            room["guards"].as_array_mut().unwrap().push(json!({"id":format!("incubator-{object_id}"), "kind":if class == "Room::DungeonIncubator" {"guard"} else {"boss"}, "at":at, "to":dest_id.filter(|v| *v != 0)}));
        } else if class == "Room::Exit" {
            if let Some(to) = dest_id
                .filter(|v| *v != 0)
                .or_else(|| data.pointer("/dest/room_id").and_then(int_value))
            {
                room["exits"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!({"id":format!("exit-{object_id}"),"to":to,"at":at}));
            }
        } else if let Some(to) = data
            .pointer("/instance/room_id")
            .and_then(int_value)
            .filter(|v| *v != 0)
        {
            let who = match class.as_str() {
                "Room::SoloInstanceEntrance" => "solo",
                "Room::GroupInstanceEntrance" => "group",
                _ => "any",
            };
            let object_kind = class
                .strip_prefix("Room::")
                .unwrap_or(&class)
                .to_lowercase();
            let world = data
                .pointer("/instance/world_id")
                .map(|v| {
                    v.as_str()
                        .map(str::to_owned)
                        .unwrap_or_else(|| v.to_string())
                })
                .unwrap_or_default();
            room["gates"].as_array_mut().unwrap().push(json!({"id":format!("{object_kind}-{object_id}"),"to":to,"world":world,"at":at,"who":who}));
        }
    }
    Ok(rooms)
}

fn int_value(value: &Value) -> Option<i64> {
    value
        .as_i64()
        .or_else(|| value.as_str().and_then(|s| s.parse().ok()))
}

fn dungeons(rooms: &BTreeMap<String, Value>) -> Map<String, Value> {
    let mut out = Map::new();
    for (room_id, room) in rooms {
        for gate in room["gates"].as_array().into_iter().flatten() {
            let Some(world) = gate["world"].as_str().filter(|w| !w.is_empty()) else {
                continue;
            };
            let mut inside: Vec<i64> = rooms
                .iter()
                .filter(|(_, r)| r["world"].as_str() == Some(world))
                .filter_map(|(id, _)| id.parse().ok())
                .collect();
            inside.sort_unstable();
            let boss = inside
                .iter()
                .flat_map(|id| {
                    rooms[&id.to_string()]["guards"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .filter(|g| g["kind"] == "boss")
                        .map(move |g| json!({"room":id,"id":g["id"]}))
                })
                .last();
            let to = gate["to"].as_i64().unwrap_or_default();
            let name = rooms
                .get(&to.to_string())
                .map(|r| r["name"].clone())
                .unwrap_or_else(|| json!(world));
            out.insert(world.into(), json!({"from":room_id.parse::<i64>().ok(),"gate":gate["id"],"who":gate["who"],"first":to,"rooms":inside,"boss":boss,"name":name}));
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exports_exits_gates_guards_and_dungeons() {
        let dir = tempfile::tempdir().unwrap();
        let db_path = dir.path().join("world.db");
        let db = Connection::open(&db_path).unwrap();
        db.execute_batch("CREATE TABLE rooms(room_id INTEGER,name TEXT,zone_id TEXT,world_id TEXT); CREATE TABLE room_objects(object_id INTEGER,room_id INTEGER,dest_id INTEGER,class TEXT,attributes TEXT); INSERT INTO rooms VALUES(1,'Entry','z','overworld'),(2,'First','z','dungeon'),(3,'Boss','z','dungeon'); INSERT INTO room_objects VALUES(10,1,2,'Room::Exit','{\"coords\":{\"x\":1,\"y\":2}}'),(11,1,NULL,'Room::InstanceEntrance','{\"instance\":{\"room_id\":2,\"world_id\":\"dungeon\"}}'),(12,3,NULL,'Room::DungeonBossIncubator','{}');").unwrap();
        drop(db);
        let rooms = collect(&db_path).unwrap();
        assert_eq!(rooms["1"]["exits"][0]["to"], 2);
        assert_eq!(rooms["1"]["exits"][0]["at"], json!([1, 2]));
        assert_eq!(rooms["1"]["gates"][0]["who"], "any");
        assert_eq!(rooms["3"]["guards"][0]["kind"], "boss");
        let ds = dungeons(&rooms);
        assert_eq!(ds["dungeon"]["rooms"], json!([2, 3]));
        assert_eq!(ds["dungeon"]["boss"]["id"], "incubator-12");
    }
}
