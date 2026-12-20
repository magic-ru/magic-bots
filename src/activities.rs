//! Non-combat activity scheduler and process-wide reservations.
pub mod arena;
pub mod dungeon;
pub mod party;
pub mod squad;
pub mod wandering;

use crate::client::Client;

pub fn options(wanted: &Value) -> Value {
    let mut out = serde_json::Map::new();
    if let Some(obj) = wanted.as_object() {
        for (k, v) in obj {
            out.insert(k.clone(), v.clone());
        }
    }
    Value::Object(out)
}
use anyhow::Result;
use serde_json::{Value, json};
use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};

pub struct Shared {
    pub squad: squad::Squad,
    pub party: party::Party,
    pub ours: Mutex<HashMap<String, String>>,
}
impl Default for Shared {
    fn default() -> Self {
        Self {
            squad: squad::Squad::default(),
            party: party::Party::default(),
            ours: Mutex::new(HashMap::new()),
        }
    }
}

pub struct Activities {
    login: String,
    options: Value,
    shared: Arc<Shared>,
    arena: Option<arena::Arena>,
    wander: Option<wandering::Wandering>,
    dungeon: dungeon::Dungeon,
    next: Instant,
}
impl Activities {
    pub fn new(login: &str, options: Value, shared: Arc<Shared>) -> Self {
        let mut arena_opts = options["arena"].clone();
        if arena_opts.is_null() {
            arena_opts = json!({})
        }
        let enabled = |k: &str| options.get(k).is_some();
        let arena = enabled("arena")
            .then(|| arena::Arena::new(login.to_owned(), arena_opts, shared.clone()));
        let wander = enabled("wander").then(|| wandering::Wandering::new(&options));
        let dungeon = dungeon::Dungeon::new(login.to_owned(), options.clone(), shared.clone());
        Self {
            login: login.to_owned(),
            options,
            shared,
            arena,
            wander,
            dungeon,
            next: Instant::now(),
        }
    }
    pub fn tick(&mut self, client: &mut Client, human: &Value, events: &[Value]) -> Result<Value> {
        if let Some(a) = self.arena.as_mut() {
            a.tick(client, events)?;
            a.in_battle(client)
        }
        let mut result = self.dungeon.tick(client, human, events)?;
        if !result.is_object() {
            result = json!({});
        }
        let dungeon_busy = self.options["dungeon"].is_object()
            && result["doing"].as_str().is_some_and(|s| !s.is_empty());
        let arena_busy = self.arena.as_ref().is_some_and(arena::Arena::busy);
        if !dungeon_busy
            && !arena_busy
            && !client.state["fight"].as_bool().unwrap_or(false)
            && Instant::now() >= self.next
            && let Some(w) = self.wander.as_mut()
        {
            w.tick(client)?;
            self.next = Instant::now() + Duration::from_secs(1);
        }
        if client.state["fight"].as_bool().unwrap_or(false) {
            result["doing"] = json!("в бою");
        } else if result["doing"].as_str().is_none_or(str::is_empty) {
            result["doing"] = json!(if self.wander.is_some() {
                "прогулка"
            } else {
                ""
            });
        }
        if let Some(id) = self.arena.as_ref().and_then(arena::Arena::claim) {
            result["claim"] = json!(format!("арена {id}"));
        } else if self.arena.is_some() && client.state["char"]["tourney"]["tourney_id"].is_string()
        {
            result["claim"] = json!(format!(
                "арена {}",
                client.state["char"]["tourney"]["tourney_id"]
                    .as_str()
                    .unwrap_or("")
            ));
        } else {
            result["claim"] = Value::Null;
        }
        let _ = &self.login;
        let _ = &self.shared;
        Ok(result)
    }
    pub fn reset(&mut self) {
        if let Some(a) = self.arena.as_mut() {
            a.reset()
        }
        if let Some(w) = self.wander.as_mut() {
            w.reset()
        }
        self.dungeon.reset();
    }
    pub fn queued_for_arena(&self) -> bool {
        self.arena.as_ref().is_some_and(arena::Arena::busy)
    }
    pub fn in_battle(&mut self, client: &Client) {
        if let Some(a) = self.arena.as_mut() {
            a.in_battle(client)
        }
    }
}
impl Drop for Activities {
    fn drop(&mut self) {
        self.reset();
    }
}
