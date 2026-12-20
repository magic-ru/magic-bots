use super::Shared;
use crate::client::Client;
use anyhow::Result;
use serde_json::{Value, json};
use std::{
    collections::HashMap,
    sync::Arc,
    time::{Duration, Instant},
};

fn should_confirm(status: &str) -> bool {
    status == "WAITING"
}

pub struct Arena {
    login: String,
    options: Value,
    shared: Arc<Shared>,
    joined: Option<String>,
    next: Instant,
    eligible: HashMap<String, bool>,
}
impl Arena {
    pub fn new(login: String, options: Value, shared: Arc<Shared>) -> Self {
        Self {
            login,
            options,
            shared,
            joined: None,
            next: Instant::now(),
            eligible: HashMap::new(),
        }
    }
    pub fn reset(&mut self) {
        if let Some(id) = self.joined.take() {
            self.shared.squad.dropped(&self.login, Some(&id));
        }
        self.shared.squad.stop_watching(&self.login);
        self.next = Instant::now();
    }
    pub fn in_battle(&mut self, client: &Client) {
        if client.state["fight"].as_bool().unwrap_or(false)
            && let Some(id) = self.joined.as_deref()
        {
            self.shared.squad.remember(&self.login, id)
        }
    }
    pub fn busy(&self) -> bool {
        self.joined.is_some()
    }
    pub fn claim(&self) -> Option<String> {
        self.joined.clone()
    }
    fn finish_match(&mut self, event: &Value) -> bool {
        if event["type"] != "ENDFIGHT"
            || !matches!(
                event["tourneystatus"].as_str(),
                Some("wintourney" | "losetourney")
            )
        {
            return false;
        }
        self.reset();
        self.eligible.clear();
        self.next = Instant::now() + Duration::from_secs(1);
        true
    }
    pub fn tick(&mut self, client: &mut Client, events: &[Value]) -> Result<()> {
        let st = client.state.clone();
        for event in events {
            if self.finish_match(event) {
                continue;
            }
            let kind = event["type"]
                .as_str()
                .or_else(|| event["tag"].as_str())
                .unwrap_or("");
            if kind == "GETTOURNEYLIST"
                && let Some(rows) = event["list"].as_array()
            {
                let level = crate::num(&st["stats"]["level"]);
                let class = crate::text(&st["char"]["class"]).to_lowercase();
                self.eligible = rows
                    .iter()
                    .filter_map(|r| {
                        let id = crate::text(&r["tourney_id"]);
                        (!id.is_empty()).then(|| (id, crate::num(&r["can_join"]) != 0))
                    })
                    .collect();
                self.shared
                    .squad
                    .remember_list(rows, &format!("{level}:{class}"), &self.login)
            }
            if kind == "TOURNEYSTATUS" || kind == "GETTOURNEYSTATUS" {
                self.shared.squad.update(event);
                let id = crate::text(&event["tourney_id"]);
                let status = event["status"].as_str().unwrap_or("");
                if status == "ADMITTING" && self.joined.as_deref() == Some(id.as_str()) {
                    self.shared.squad.remember(&self.login, &id);
                }
                if !id.is_empty() && ["WAITING", "READY", "BATTLE"].contains(&status) {
                    self.joined = Some(id.clone());
                    // The server accepts READYTOURNEY only for a live WAITING
                    // claim. READY/BATTLE are later states and must not be re-confirmed.
                    if should_confirm(status) {
                        client.send("READYTOURNEY", json!({"tourney_id":id}))?;
                    }
                }
                if ["CANCEL", "CANCELLED", "WIN", "LOSE", "FINISHED"]
                    .contains(&event["status"].as_str().unwrap_or(""))
                    && self.joined.as_deref() == Some(&id)
                {
                    self.reset()
                }
            }
            if kind == "JOINTOURNEYERROR"
                && self.joined.as_deref().is_some_and(|joined| {
                    event["tourney_id"]
                        .as_str()
                        .is_none_or(|id| id.is_empty() || id == joined)
                })
            {
                self.reset();
            }
        }
        if st["fight"].as_bool().unwrap_or(false) {
            return Ok(());
        }
        if let Some(id) = self.joined.clone() {
            if self
                .shared
                .squad
                .surplus(&id, self.options["humans"].as_i64().unwrap_or(1))
                .contains(&self.login)
            {
                client.send("LEAVETOURNEY", json!({"tourney_id":id}))?;
                self.reset();
            }
            return Ok(());
        }
        if Instant::now() < self.next {
            return Ok(());
        }
        self.next = Instant::now()
            + Duration::from_secs_f64(self.options["retry"].as_f64().unwrap_or(5.0).max(0.5));
        let stats = &st["stats"];
        let level = crate::num(&stats["level"]);
        let class = crate::text(&st["char"]["class"]).to_lowercase();
        let scope = format!("{level}:{class}");
        if self.shared.squad.watching(&self.login, &scope) {
            client.send("GETTOURNEYLIST", json!({}))?;
        }
        let rows = self.shared.squad.arenas_known(&scope);
        let wanted = &self.options["tourney"];
        let selected = rows
            .iter()
            .filter(|r| r["status"] == "ADMITTING")
            .filter(|r| {
                crate::num(&r["min_level"]) <= level
                    && (r["max_level"].is_null() || crate::num(&r["max_level"]) >= level)
            })
            .filter(|r| wanted.is_null() || crate::text(&r["tourney_id"]) == crate::text(wanted))
            .filter(|r| {
                self.options["any_level"].as_bool().unwrap_or(false)
                    || crate::num(&r["max_level"]) - crate::num(&r["min_level"])
                        <= self.options["span"].as_i64().unwrap_or(1)
            })
            .min_by_key(|r| {
                (
                    crate::num(&r["max_level"]) - crate::num(&r["min_level"]),
                    crate::num(&r["req_claims"]) - crate::num(&r["claims"]),
                )
            });
        if let Some(row) = selected {
            let id = crate::text(&row["tourney_id"]);
            if self.eligible.get(&id) == Some(&false) {
                return Ok(());
            }
            let fee = crate::num(&row["fee"]["money"]);
            let money = crate::num(&st["char"]["money"]);
            if fee > 0 && money < fee {
                return Ok(());
            }
            if self.shared.squad.may_join(
                &self.login,
                &id,
                self.options["humans"].as_i64().unwrap_or(1),
            ) {
                self.joined = Some(id.clone());
                client.send("JOINTOURNEY", json!({"tourney_id":id}))?;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn final_result_releases_a_seat_but_next_round_keeps_it() {
        let shared = Arc::new(Shared::default());
        let mut a = Arena::new("one".into(), json!({}), shared.clone());
        a.joined = Some("77".into());
        shared.squad.remember("one", "77");
        assert!(!a.finish_match(&json!({"type":"ENDFIGHT","tourneystatus":"nexttour"})));
        assert_eq!(shared.squad.size("77"), 1);
        assert!(a.finish_match(&json!({"type":"ENDFIGHT","tourneystatus":"wintourney"})));
        assert!(!a.busy());
        assert_eq!(shared.squad.size("77"), 0);
    }

    #[test]
    fn only_waiting_status_is_confirmed() {
        assert!(should_confirm("WAITING"));
        for status in ["READY", "BATTLE", "ADMITTING", "FINISHED"] {
            assert!(
                !should_confirm(status),
                "unexpected confirmation for {status}"
            );
        }
    }
}
