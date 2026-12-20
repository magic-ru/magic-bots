//! Process-wide coordination for arena signups.
use serde_json::Value;
use std::collections::HashMap;
use std::sync::Mutex;
use std::time::Instant;

#[derive(Default)]
pub struct Squad {
    state: Mutex<State>,
}
#[derive(Default)]
struct State {
    arenas: HashMap<String, Value>,
    visible: HashMap<String, Vec<String>>,
    claims: HashMap<String, HashMap<String, bool>>,
    order: HashMap<String, Vec<String>>,
    watchers: HashMap<String, (String, Instant)>,
}
fn id(row: &Value) -> String {
    crate::text(&row["tourney_id"])
}
fn integer(v: &Value, default: i64) -> i64 {
    if v.is_null() { default } else { crate::num(v) }
}
impl Squad {
    pub fn watching(&self, login: &str, scope: &str) -> bool {
        let now = Instant::now();
        let mut s = self.state.lock().unwrap();
        if let Some((owner, at)) = s.watchers.get(scope)
            && owner != login
            && now.duration_since(*at).as_secs_f64() < 4.0
        {
            return false;
        }
        s.watchers.insert(scope.to_owned(), (login.to_owned(), now));
        true
    }
    pub fn stop_watching(&self, login: &str) {
        self.state
            .lock()
            .unwrap()
            .watchers
            .retain(|_, (who, _)| who != login);
    }
    pub fn remember_list(&self, rows: &[Value], scope: &str, login: &str) {
        let mut s = self.state.lock().unwrap();
        if s.watchers.get(scope).is_some_and(|(who, _)| who != login) {
            return;
        }
        let ids: Vec<_> = rows
            .iter()
            .filter_map(|r| {
                let key = id(r);
                if key.is_empty() { None } else { Some(key) }
            })
            .collect();
        for row in rows {
            let key = id(row);
            if key.is_empty() {
                continue;
            }
            let clean = row
                .as_object()
                .map(|o| {
                    o.iter()
                        .filter(|(k, _)| k.as_str() != "can_join")
                        .map(|(k, v)| (k.clone(), v.clone()))
                        .collect()
                })
                .map(Value::Object)
                .unwrap_or_default();
            let old = s.arenas.entry(key).or_default();
            if old.is_null() {
                *old = Value::Object(Default::default());
            }
            if !(old["status"] == "RUNNING" && clean["status"] == "ADMITTING")
                && let (Some(a), Some(b)) = (old.as_object_mut(), clean.as_object())
            {
                for (k, v) in b {
                    a.insert(k.clone(), v.clone());
                }
            }
        }
        s.visible.insert(scope.to_owned(), ids);
    }
    pub fn update(&self, row: &Value) {
        let key = id(row);
        if key.is_empty() {
            return;
        }
        let mut s = self.state.lock().unwrap();
        let a = s.arenas.entry(key).or_default();
        if a.is_null() {
            *a = Value::Object(Default::default());
        }
        if row["status"] == "ADMITTING"
            && matches!(
                a["status"].as_str(),
                Some("RUNNING" | "FINISHED" | "CANCELLED")
            )
        {
            return;
        }
        if let (Some(a), Some(b)) = (a.as_object_mut(), row.as_object()) {
            for (k, v) in b {
                a.insert(k.clone(), v.clone());
            }
        }
    }
    pub fn arenas_known(&self, scope: &str) -> Vec<Value> {
        let s = self.state.lock().unwrap();
        s.visible
            .get(scope)
            .into_iter()
            .flatten()
            .filter_map(|k| s.arenas.get(k).cloned())
            .collect()
    }
    pub fn arena(&self, key: &str) -> Value {
        self.state
            .lock()
            .unwrap()
            .arenas
            .get(key)
            .cloned()
            .unwrap_or_default()
    }
    pub fn humans(&self, key: &str) -> i64 {
        let s = self.state.lock().unwrap();
        let all = integer(&s.arenas.get(key).unwrap_or(&Value::Null)["claims"], 0);
        let ours = s
            .claims
            .get(key)
            .map(|m| m.values().filter(|v| **v).count() as i64)
            .unwrap_or(0);
        (all - ours).max(0)
    }
    pub fn may_join(&self, login: &str, key: &str, keep: i64) -> bool {
        let mut s = self.state.lock().unwrap();
        let row = s.arenas.get(key).cloned().unwrap_or_default();
        if row["status"] != "ADMITTING" {
            return false;
        }
        let humans = (integer(&row["claims"], 0)
            - s.claims
                .get(key)
                .map(|m| m.values().filter(|v| **v).count() as i64)
                .unwrap_or(0))
        .max(0);
        let req = integer(&row["req_claims"], 0);
        let ours = s.claims.entry(key.into()).or_default();
        if ours.contains_key(login) {
            return true;
        }
        if ours.len() as i64 >= (req - humans.max(keep)).max(0) {
            return false;
        }
        ours.insert(login.into(), false);
        s.order.entry(key.into()).or_default().push(login.into());
        true
    }
    pub fn remember(&self, login: &str, key: &str) {
        let mut s = self.state.lock().unwrap();
        let ours = s.claims.entry(key.into()).or_default();
        if !ours.contains_key(login) {
            s.order.entry(key.into()).or_default().push(login.into());
        }
        s.claims.get_mut(key).unwrap().insert(login.into(), true);
    }
    pub fn dropped(&self, login: &str, key: Option<&str>) {
        let mut s = self.state.lock().unwrap();
        for (k, m) in &mut s.claims {
            if key.is_none_or(|x| x == k) {
                m.remove(login);
            }
        }
        for (k, order) in &mut s.order {
            if key.is_none_or(|x| x == k) {
                order.retain(|name| name != login);
            }
        }
        s.claims.retain(|_, m| !m.is_empty());
    }
    pub fn surplus(&self, key: &str, keep: i64) -> Vec<String> {
        let s = self.state.lock().unwrap();
        let row = s.arenas.get(key).cloned().unwrap_or_default();
        let ours = s.claims.get(key);
        let Some(ours) = ours else { return vec![] };
        if ours.values().any(|confirmed| !confirmed) {
            return vec![];
        }
        let humans =
            (integer(&row["claims"], 0) - ours.values().filter(|v| **v).count() as i64).max(0);
        let want = (integer(&row["req_claims"], 0) - humans.max(keep)).max(0) as usize;
        let count = ours.len().saturating_sub(want);
        s.order
            .get(key)
            .map(|order| order.iter().rev().take(count).cloned().collect())
            .unwrap_or_default()
    }
    pub fn size(&self, key: &str) -> usize {
        self.state
            .lock()
            .unwrap()
            .claims
            .get(key)
            .map_or(0, HashMap::len)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn keeps_human_places_and_releases_surplus_bots() {
        let squad = Squad::default();
        squad.watching("a", "5:mage");
        squad.remember_list(
            &[json!({"tourney_id":"7","status":"ADMITTING","req_claims":4,"claims":3})],
            "5:mage",
            "a",
        );
        squad.remember("old1", "7");
        squad.remember("old2", "7");
        assert_eq!(squad.humans("7"), 1);
        assert!(squad.may_join("one", "7", 1));
        squad.update(&json!({"tourney_id":"7","claims":4}));
        assert!(!squad.may_join("two", "7", 1));
        // The server count may already include our pending signup.
        assert!(squad.surplus("7", 1).is_empty());
        squad.remember("one", "7");
        assert!(squad.surplus("7", 1).is_empty());
        // Reserve a second seat when the configuration changes.
        assert_eq!(squad.surplus("7", 2), vec!["one"]);
        squad.dropped("one", Some("7"));
        assert_eq!(squad.size("7"), 2);
    }
    #[test]
    fn only_one_fresh_arena_watcher_per_scope() {
        let squad = Squad::default();
        assert!(squad.watching("a", "scope"));
        assert!(!squad.watching("b", "scope"));
    }
}
