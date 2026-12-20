use super::Log;
use crate::{
    activities::{Activities, Shared},
    client::{Client, Rejected},
    combat::Brain,
    human,
};
use serde_json::{Value, json};
use std::{
    sync::{
        Arc, Mutex,
        atomic::{AtomicBool, Ordering},
    },
    thread,
    time::{Duration, Instant},
};

pub(super) struct Bot {
    pub login: String,
    password: String,
    options: Value,
    game: Value,
    human: Value,
    squad: Mutex<String>,
    squad_at: usize,
    shared: Arc<Shared>,
    stop: Arc<AtomicBool>,
    pub halt: AtomicBool,
    active: AtomicBool,
    log: Arc<Log>,
    status: Mutex<Value>,
    name: Mutex<String>,
}
impl Bot {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        login: &str,
        password: &str,
        options: Value,
        game: Value,
        human: Value,
        squad: String,
        squad_at: usize,
        shared: Arc<Shared>,
        stop: Arc<AtomicBool>,
        log: Arc<Log>,
    ) -> Self {
        Self {
            login: login.into(),
            password: password.into(),
            options,
            game,
            human,
            squad: Mutex::new(squad),
            squad_at,
            shared,
            stop,
            halt: AtomicBool::new(false),
            active: AtomicBool::new(false),
            log,
            status: Mutex::new(
                json!({"doing":"не в игре","claim":null,"dungeon":false,"alive":false}),
            ),
            name: Mutex::new(login.into()),
        }
    }
    fn say(&self, m: &str) {
        self.log.add(&self.login, &self.name.lock().unwrap(), m)
    }
    fn stopping(&self) -> bool {
        self.halt.load(Ordering::Acquire) || self.stop.load(Ordering::Acquire)
    }
    pub fn enter_pause(&self) -> Duration {
        human::pause(&self.human, "enter")
    }
    pub fn run(&self, minutes: u64) {
        if self
            .active
            .compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire)
            .is_err()
        {
            return;
        }
        let _active = ActiveGuard(&self.active);
        let bounded_minutes = minutes.min(10 * 365 * 24 * 60);
        let deadline = (bounded_minutes > 0).then(|| {
            Instant::now()
                .checked_add(Duration::from_secs(bounded_minutes * 60))
                .unwrap_or_else(Instant::now)
        });
        let mut fails = 0_u8;
        let mut retry = Duration::from_secs(5);
        while !self.stopping() && deadline.is_none_or(|d| Instant::now() < d) {
            let started = Instant::now();
            match self.session(deadline) {
                Ok(()) => break,
                Err(e) => {
                    if let Some(r) = e.downcast_ref::<Rejected>().filter(|r| r.hopeless()) {
                        self.status.lock().unwrap()["doing"] = json!("не пускают");
                        self.say(&format!("аккаунт не пускают: {r}"));
                        break;
                    } else {
                        fails = fails.saturating_add(1);
                        self.say(&format!("сорвалось: {e}"));
                    }
                }
            }
            if self.stopping() {
                break;
            }
            if fails >= 5 {
                self.say("5 раз подряд не вышло, больше не пробую");
                break;
            }
            let end = Instant::now()
                .checked_add(retry)
                .unwrap_or_else(Instant::now);
            while Instant::now() < end
                && !self.stopping()
                && deadline.is_none_or(|d| Instant::now() < d)
            {
                thread::sleep((end - Instant::now()).min(Duration::from_millis(100)));
            }
            retry = (retry * 2).min(Duration::from_secs(60));
            if started.elapsed() >= Duration::from_secs(30) {
                fails = 0;
                retry = Duration::from_secs(5)
            }
        }
        if self.status.lock().unwrap()["doing"] != "не пускают" {
            self.status.lock().unwrap()["doing"] = json!(if self.stopping() {
                "остановлен"
            } else {
                "не в игре"
            });
        }
        self.status.lock().unwrap()["alive"] = json!(false);
    }
    fn session(&self, deadline: Option<Instant>) -> crate::Result<()> {
        if self.stopping() {
            return Ok(());
        }
        let host = self.game["host"].as_str().unwrap_or("127.0.0.1");
        let port = crate::num(&self.game["port"]).clamp(0, u16::MAX as i64) as u16;
        let idx = crate::num(&self.game["char"]).max(0) as usize;
        let mut c = Client::connect(host, port, &self.login, &self.password, idx)?;
        c.set_stop(self.stop.clone());
        let result = self.live(&mut c, deadline);
        c.close();
        self.shared.ours.lock().unwrap().remove(&self.login);
        result
    }
    fn poll_actions(&self, c: &mut Client, deadline: Option<Instant>) -> crate::Result<Vec<Value>> {
        c.pump(Duration::from_millis(250))?;
        let mut events = c.drain_events();
        let delay = if events.iter().any(|e| e["type"] == "CHARROUND") {
            "turn"
        } else if events.iter().any(|e| e["type"] == "CHARABILITY") {
            "hit"
        } else if events
            .iter()
            .any(|e| e["type"] == "CHARMOVE" || e["type"] == "CHARSTOP")
        {
            "move"
        } else if c.state["fight"] != true && events.iter().any(|e| e["type"] == "GETROOM") {
            "touch"
        } else if c.state["fight"] != true && events.is_empty() {
            "think"
        } else {
            ""
        };
        let until = Instant::now() + human::pause(&self.human, delay);
        while Instant::now() < until
            && !self.stopping()
            && deadline.is_none_or(|d| Instant::now() < d)
        {
            c.pump(
                until
                    .saturating_duration_since(Instant::now())
                    .min(Duration::from_millis(100)),
            )?;
            let fresh = c.drain_events();
            let urgent = fresh.iter().any(|e| {
                matches!(
                    e["type"].as_str(),
                    Some(
                        "STARTFIGHT"
                            | "ENDFIGHT"
                            | "CHARROUND"
                            | "GROUPFIGHTCONFIRMSHOW"
                            | "CHANGEROOM"
                    )
                )
            });
            events.extend(fresh);
            if urgent {
                break;
            }
        }

        Ok(events)
    }

    fn live(&self, c: &mut Client, deadline: Option<Instant>) -> crate::Result<()> {
        *self.name.lock().unwrap() = c.state["char"]["name"]
            .as_str()
            .unwrap_or(&self.login)
            .to_owned();
        self.shared
            .ours
            .lock()
            .unwrap()
            .insert(self.login.clone(), crate::text(&c.state["uid"]));
        let _ours = OursGuard {
            shared: self.shared.clone(),
            login: self.login.clone(),
        };
        let mut acts = Activities::new(&self.login, self.options.clone(), self.shared.clone());
        let mut combat = Brain::default();
        let mut retreats = 0;
        let mut waiting_since = None;
        {
            let mut status = self.status.lock().unwrap();
            *status = crate::state::summary(&c.state);
            status["doing"] = json!("вошёл");
            status["alive"] = json!(true);
            status["claim"] = Value::Null;
            status["dungeon"] = json!(false);
        }
        let result = (|| -> crate::Result<()> {
            loop {
                if self.stopping() || deadline.is_some_and(|d| Instant::now() >= d) {
                    break;
                }
                let events = self.poll_actions(c, deadline)?;
                if self.stopping() || deadline.is_some_and(|d| Instant::now() >= d) {
                    break;
                }
                let delta;
                if c.state["fight"].as_bool() == Some(true)
                    || c.state["my_turn"].as_bool() == Some(true)
                {
                    let fight = &self.options["fight"];
                    let placement = c.state["situation"] == "placement";
                    let elapsed = if placement {
                        waiting_since.get_or_insert_with(Instant::now).elapsed()
                    } else {
                        waiting_since = None;
                        Duration::ZERO
                    };
                    let action = if placement && wait_for_party(&c.state, fight, elapsed) {
                        "расстановка: жду своих"
                    } else if c.state["my_turn"] == true
                        && c.state["battle_class"] == "Battle::PvE"
                        && acts.queued_for_arena()
                        && fight["retreat"] == true
                        && retreats < crate::num(&fight["retries"])
                    {
                        retreats += 1;
                        c.send("CHARRETREAT", json!({}))?;
                        c.pump(Duration::from_millis(500))?;
                        if c.state["fight"] == true && c.state["my_turn"] == true {
                            c.send("TURNFINISH", json!({}))?;
                            c.state["my_turn"] = json!(false);
                        }
                        "отступаю"
                    } else {
                        combat.tick(c, &self.options, &self.human, &events)?;
                        if c.state["my_turn"] == true {
                            "мой ход"
                        } else {
                            "в бою"
                        }
                    };
                    delta = json!({"doing":action});
                    acts.in_battle(c);
                } else {
                    retreats = 0;
                    waiting_since = None;
                    delta = acts.tick(c, &self.human, &events)?;
                }
                if let Some(fields) = delta.as_object() {
                    let mut s = self.status.lock().unwrap();
                    for (k, v) in fields {
                        s[k] = v.clone()
                    }
                }
                let summary = crate::state::summary(&c.state);
                if let Some(fields) = summary.as_object() {
                    let mut s = self.status.lock().unwrap();
                    for (k, v) in fields {
                        s[k] = v.clone()
                    }
                }
                if self.stopping() {
                    break;
                }
            }
            Ok(())
        })();
        self.say(if self.stopping() {
            "остановлен"
        } else {
            "время вышло, выхожу"
        });
        acts.reset();
        self.status.lock().unwrap()["alive"] = json!(false);
        result
    }
    pub fn state(&self) -> Value {
        let mut s = self.status.lock().unwrap().clone();
        s["login"] = json!(self.login);
        s["name"] = json!(self.name.lock().unwrap().clone());
        s["squad"] = json!(self.squad.lock().unwrap().clone());
        let _ = self.squad_at;
        s
    }
    pub fn close(&self) {
        self.halt.store(true, Ordering::Release)
    }
}
fn wait_for_party(state: &Value, opts: &Value, elapsed: Duration) -> bool {
    let seconds = opts["hold"].as_f64().unwrap_or_default();
    let remaining = state["place_left"].as_f64().unwrap_or_default();
    if elapsed.as_secs_f64() >= seconds
        || (remaining > 0.0 && remaining - elapsed.as_secs_f64() <= 5.0)
    {
        return false;
    }
    state["group"]["members"].as_array().is_some_and(|members| {
        members.iter().any(|m| {
            let uid = crate::text(m);
            uid != crate::text(&state["uid"])
                && state["objects"].get(format!("person-{uid}")).is_none()
                && state["objects"].get(&uid).is_none()
        })
    })
}

#[test]
fn placement_waits_only_for_absent_group_members() {
    let mut state = json!({"group":{"members":["3","4"]},"uid":"3","objects":{},"place_left":30.0});
    let opts = json!({"hold":8});
    assert!(wait_for_party(&state, &opts, Duration::ZERO));
    assert!(!wait_for_party(&state, &opts, Duration::from_secs(8)));
    state["objects"]["person-4"] = json!({});
    assert!(!wait_for_party(&state, &opts, Duration::ZERO));
}

struct ActiveGuard<'a>(&'a AtomicBool);
impl Drop for ActiveGuard<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::Release)
    }
}

struct OursGuard {
    shared: Arc<Shared>,
    login: String,
}
impl Drop for OursGuard {
    fn drop(&mut self) {
        self.shared.ours.lock().unwrap().remove(&self.login);
    }
}
