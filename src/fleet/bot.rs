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
        self.status.lock().unwrap()["doing"] = json!("вошёл");
        self.status.lock().unwrap()["alive"] = json!(true);
        let result = (|| -> crate::Result<()> {
            loop {
                if self.stopping() || deadline.is_some_and(|d| Instant::now() >= d) {
                    break;
                }
                c.pump(Duration::from_millis(250))?;
                let events = c.drain_events();
                let mut delta = crate::state::summary(&c.state);
                if c.state["fight"].as_bool() == Some(true)
                    || c.state["my_turn"].as_bool() == Some(true)
                {
                    combat.tick(c, &self.options, &self.human, &events)?;
                    acts.in_battle(c);
                } else {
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
