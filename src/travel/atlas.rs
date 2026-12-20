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
            .find(|d| d["to"].as_i64() == Some(to))
            .cloned()
    }
    pub fn dungeon(&self, key: &str) -> Value {
        self.dungeons
            .get(key)
            .cloned()
            .unwrap_or(serde_json::json!({}))
    }
    pub fn gate(&self, room: i64, world: Option<&str>) -> Option<Value> {
        self.room(room)["gates"]
            .as_array()?
            .iter()
            .find(|g| world.is_none_or(|w| g["world"] == w))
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
