//! Room graph embedded from atlas.json.
use serde_json::Value;
use std::collections::{HashMap, VecDeque};
pub struct Atlas {
    pub rooms: Value,
    pub dungeons: Value,
}
impl Default for Atlas {
    fn default() -> Self {
        Self::embedded()
    }
}
impl Atlas {
    pub fn embedded() -> Self {
        let d: Value =
            serde_json::from_str(include_str!("../../atlas.json")).unwrap_or(Value::Null);
        Self {
            rooms: d["rooms"].clone(),
            dungeons: d["dungeons"].clone(),
        }
    }
    pub fn new(data: Value) -> Self {
        Self {
            rooms: data["rooms"].clone(),
            dungeons: data["dungeons"].clone(),
        }
    }
    pub fn room(&self, id: i64) -> Value {
        self.rooms[id.to_string()]
            .clone()
            .as_object()
            .map(|_| self.rooms[id.to_string()].clone())
            .unwrap_or_else(|| serde_json::json!({}))
    }
    pub fn name(&self, id: i64) -> String {
        self.room(id)["name"]
            .as_str()
            .filter(|s| !s.is_empty())
            .unwrap_or("")
            .to_owned()
            .if_empty(id.to_string())
    }
    pub fn world(&self, id: i64) -> String {
        self.room(id)["world"].as_str().unwrap_or("").to_string()
    }
    pub fn find(&self, name: &str) -> Vec<i64> {
        let q = name.trim().to_lowercase();
        let rows = self
            .rooms
            .as_object()
            .into_iter()
            .flatten()
            .filter_map(|(id, r)| {
                Some((id.parse::<i64>().ok()?, r["name"].as_str()?.to_lowercase()))
            })
            .collect::<Vec<_>>();
        let exact: Vec<_> = rows.iter().filter(|x| x.1 == q).map(|x| x.0).collect();
        let mut out = if exact.is_empty() {
            rows.iter()
                .filter(|x| x.1.starts_with(&q))
                .map(|x| x.0)
                .collect()
        } else {
            exact
        };
        out.sort();
        out
    }
    pub fn route(&self, start: i64, goal: i64) -> Option<Vec<Value>> {
        if start == goal {
            return Some(vec![]);
        }
        let s = start.to_string();
        let g = goal.to_string();
        if !self.rooms.get(&s).is_some() || !self.rooms.get(&g).is_some() {
            return None;
        }
        let world = self.rooms[&s]["world"].clone();
        let mut seen: HashMap<String, Option<(String, Value)>> = HashMap::from([(s.clone(), None)]);
        let mut q = VecDeque::from([s.clone()]);
        while let Some(h) = q.pop_front() {
            if h == g {
                break;
            }
            for d in self.rooms[&h]["exits"].as_array().into_iter().flatten() {
                let to = d["to"]
                    .as_i64()
                    .map(|x| x.to_string())
                    .unwrap_or_else(|| d["to"].as_str().unwrap_or("").to_owned());
                if seen.contains_key(&to)
                    || self.rooms.get(&to).is_none()
                    || self.rooms[&to]["world"] != world
                {
                    continue;
                }
                seen.insert(to.clone(), Some((h.clone(), d.clone())));
                q.push_back(to)
            }
        }
        if !seen.contains_key(&g) {
            return None;
        }
        let mut path = vec![];
        let mut h = g;
        while let Some(Some((prev, d))) = seen.get(&h) {
            let mut row =
                serde_json::json!({"from":prev.parse::<i64>().ok(),"id":d["id"],"to":d["to"]});
            if !d["at"].is_null() {
                row["at"] = d["at"].clone()
            }
            path.push(row);
            h = prev.clone()
        }
        path.reverse();
        Some(path)
    }
    pub fn door_to(&self, room: i64, to: i64) -> Option<Value> {
        self.room(room)["exits"]
            .as_array()?
            .iter()
            .find(|d| {
                d["to"].as_i64() == Some(to)
                    || d["to"].as_str().and_then(|value| value.parse::<i64>().ok()) == Some(to)
            })
            .cloned()
    }
    pub fn dungeon(&self, key: &str) -> Value {
        self.dungeons
            .get(key)
            .cloned()
            .unwrap_or(serde_json::json!({}))
    }
    pub fn gate(&self, room: i64, world: Option<&str>) -> Option<Value> {
        let gates = self.room(room)["gates"].as_array()?.clone();
        let preferred = world.and_then(|w| self.dungeon(w)["gate"].as_str().map(str::to_owned));
        gates
            .iter()
            .find(|g| {
                world.is_none_or(|w| g["world"] == w)
                    && preferred.as_deref().is_some_and(|id| g["id"] == id)
            })
            .or_else(|| gates.iter().find(|g| world.is_none_or(|w| g["world"] == w)))
            .cloned()
    }
}
trait EmptyFallback {
    fn if_empty(self, fallback: String) -> String;
}
impl EmptyFallback for String {
    fn if_empty(self, fallback: String) -> String {
        if self.is_empty() { fallback } else { self }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn embedded_atlas_routes_match_every_real_exit() {
        let atlas = Atlas::embedded();
        for (room_id, room) in atlas.rooms.as_object().unwrap() {
            let from = room_id.parse::<i64>().unwrap();
            for exit in room["exits"].as_array().into_iter().flatten() {
                let to = exit["to"]
                    .as_i64()
                    .or_else(|| exit["to"].as_str().and_then(|v| v.parse().ok()))
                    .unwrap();
                assert_eq!(atlas.door_to(from, to).unwrap()["to"], exit["to"]);
                if atlas.world(from) == atlas.world(to) && !atlas.world(to).is_empty() {
                    let hop = atlas.route(from, to).unwrap().remove(0);
                    assert!(
                        room["exits"]
                            .as_array()
                            .unwrap()
                            .iter()
                            .any(|candidate| candidate["to"] == exit["to"]
                                && candidate["id"] == hop["id"])
                    );
                }
            }
        }
    }

    #[test]
    fn embedded_dungeon_gates_match_their_source_room() {
        let atlas = Atlas::embedded();
        for (world, dungeon) in atlas.dungeons.as_object().unwrap() {
            let from = dungeon["from"].as_i64().unwrap();
            let gate = atlas.gate(from, Some(world)).unwrap();
            assert_eq!(gate["id"], dungeon["gate"], "{world}");
            assert!(atlas.room(dungeon["first"].as_i64().unwrap()).is_object());
        }
    }
}
