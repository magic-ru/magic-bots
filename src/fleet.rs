//! Fleet orchestration and bounded status log.
mod bot;
use crate::{accounts, activities, settings};
use serde_json::{Value, json};
use std::{
    collections::{HashMap, VecDeque},
    sync::{
        Arc, Mutex,
        atomic::{AtomicBool, Ordering},
    },
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};

const LOG_LINES: usize = 500;
const START_PAUSE: f64 = 1.5;
const STOP_WAIT: Duration = Duration::from_secs(20);

#[derive(Default)]
struct LogInner {
    first: u64,
    next: u64,
    lines: VecDeque<Value>,
}
#[derive(Default)]
struct Log(Mutex<LogInner>);
impl Log {
    fn add(&self, login: &str, name: &str, message: &str) {
        let mut l = self.0.lock().unwrap();
        if l.lines.len() == LOG_LINES {
            l.lines.pop_front();
            l.first += 1;
        }
        l.lines.push_back(json!({"at":chrono::Local::now().format("%H:%M:%S").to_string(),"login":login,"name":name,"text":message}));
        l.next += 1;
    }
    fn since(&self, cursor: u64) -> Value {
        let l = self.0.lock().unwrap();
        let start = cursor.max(l.first).min(l.next);
        json!({"next":l.next,"lines":l.lines.iter().skip((start-l.first) as usize).cloned().collect::<Vec<_>>()})
    }
}
struct Entry {
    bot: Arc<bot::Bot>,
    minutes: u64,
}
struct Inner {
    start_pause: Duration,
    plan: Vec<Entry>,
    handles: HashMap<String, JoinHandle<()>>,
    launcher: Option<JoinHandle<()>>,
    stop: Arc<AtomicBool>,
    rejected: Vec<String>,
}
#[derive(Clone)]
pub struct Fleet {
    inner: Arc<Mutex<Inner>>,
    log: Arc<Log>,
}
impl Default for Fleet {
    fn default() -> Self {
        Self::new()
    }
}
impl Fleet {
    pub fn new() -> Self {
        Self {
            inner: Arc::new(Mutex::new(Inner {
                start_pause: Duration::from_secs_f64(START_PAUSE),
                plan: vec![],
                handles: HashMap::new(),
                launcher: None,
                stop: Arc::new(AtomicBool::new(false)),
                rejected: vec![],
            })),
            log: Arc::new(Log::default()),
        }
    }
    pub fn start(&self, config: &Value) -> crate::Result<()> {
        {
            let mut i = self.inner.lock().unwrap();
            if running(&i) {
                return Ok(());
            }
            let path = accounts::path(config);
            let raw = accounts::read(&path)?;
            let mut pairs = accounts::parse(&raw);
            let skip = config["skip"].as_array().cloned().unwrap_or_default();
            pairs.retain(|(login, _)| {
                !skip.iter().any(|v| v.as_str() == Some(login)) && !i.rejected.contains(login)
            });
            if pairs.is_empty() {
                anyhow::bail!("некого выпускать: проверьте accounts.txt")
            }
            let squads = config["squads"].as_array().cloned().unwrap_or_default();
            if squads.is_empty() {
                anyhow::bail!("в config.json нет ни одного состава")
            }
            let shared = Arc::new(activities::Shared::default());
            let human_opts = settings::human();
            let mut human_config = human_opts.clone();
            settings::merge(&mut human_config, &config["humanize"]);
            let pause_secs = config["start_pause"]
                .as_f64()
                .filter(|x| x.is_finite())
                .unwrap_or(START_PAUSE)
                .clamp(0.0, 86_400.0);
            let stop = Arc::new(AtomicBool::new(false));
            let mut plan = Vec::new();
            let mut taken = 0;
            let default = crate::num(&config["minutes"]).max(0) as u64;
            for (n, s) in squads.iter().enumerate() {
                let title = s["name"]
                    .as_str()
                    .filter(|x| !x.trim().is_empty())
                    .map(str::to_owned)
                    .unwrap_or_else(|| format!("состав {}", n + 1));
                let count = crate::num(&s["count"]).max(0) as usize;
                let end = (taken + count).min(pairs.len());
                let share = &pairs[taken.min(pairs.len())..end];
                if share.len() < count {
                    self.log.add(
                        "",
                        "флот",
                        &format!(
                            "«{title}»: не хватило аккаунтов, просили {count}, дали {}",
                            share.len()
                        ),
                    )
                }
                taken = end;
                let minutes = crate::num(&s["minutes"]).max(0) as u64;
                for (login, password) in share {
                    let opts = settings::activity_options(&s["do"]);
                    plan.push(Entry {
                        bot: Arc::new(bot::Bot::new(
                            login,
                            password,
                            opts,
                            config["game"].clone(),
                            human_config.clone(),
                            title.clone(),
                            n,
                            shared.clone(),
                            stop.clone(),
                            self.log.clone(),
                        )),
                        minutes: if minutes == 0 { default } else { minutes },
                    })
                }
            }
            if plan.is_empty() {
                anyhow::bail!("составы есть, а ботов не набралось")
            }
            i.start_pause = Duration::from_secs_f64(pause_secs);
            i.plan = plan;
            i.handles.clear();
            i.stop = stop.clone();
            i.launcher = None;
            stop
        };
        self.launch();
        Ok(())
    }
    fn launch(&self) {
        let this = self.clone();
        let h = thread::spawn(move || {
            let (plan, stop, pause) = {
                let i = this.inner.lock().unwrap();
                (
                    i.plan
                        .iter()
                        .map(|e| (e.bot.clone(), e.minutes))
                        .collect::<Vec<_>>(),
                    i.stop.clone(),
                    i.start_pause,
                )
            };
            for (b, m) in plan {
                if stop.load(Ordering::Relaxed) {
                    break;
                }
                let delay = pause.saturating_add(b.enter_pause());
                this.raise(b, m);
                let until = Instant::now()
                    .checked_add(delay)
                    .unwrap_or_else(Instant::now);
                while Instant::now() < until && !stop.load(Ordering::Relaxed) {
                    thread::sleep(Duration::from_millis(100));
                }
            }
        });
        self.inner.lock().unwrap().launcher = Some(h);
    }
    fn raise(&self, b: Arc<bot::Bot>, minutes: u64) {
        let login = b.login.clone();
        let h = thread::spawn(move || b.run(minutes));
        self.inner.lock().unwrap().handles.insert(login, h);
    }
    pub fn stop(&self) {
        let (stop, plan) = {
            let i = self.inner.lock().unwrap();
            (
                i.stop.clone(),
                i.plan.iter().map(|e| e.bot.clone()).collect::<Vec<_>>(),
            )
        };
        stop.store(true, Ordering::SeqCst);
        // Publish the fleet stop before waking each bot. A launcher may be
        // raising another entry concurrently; it must see the stop flag
        // before that bot can enter a session.
        for bot in &plan {
            bot.close();
        }
        let deadline = Instant::now()
            .checked_add(STOP_WAIT)
            .unwrap_or_else(Instant::now);
        while self.running() && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(100));
        }
        let completed = {
            let mut i = self.inner.lock().unwrap();
            let mut finished = Vec::new();
            let handles = std::mem::take(&mut i.handles);
            for (login, handle) in handles {
                if handle.is_finished() {
                    finished.push(handle);
                } else {
                    i.handles.insert(login, handle);
                }
            }
            if i.launcher.as_ref().is_some_and(JoinHandle::is_finished)
                && let Some(handle) = i.launcher.take()
            {
                finished.push(handle);
            }
            finished
        };
        for handle in completed {
            let _ = handle.join();
        }
    }
    pub fn running(&self) -> bool {
        running(&self.inner.lock().unwrap())
    }
    pub fn state(&self) -> Value {
        let mut i = self.inner.lock().unwrap();
        let newly_rejected: Vec<String> = i
            .plan
            .iter()
            .filter(|e| e.bot.state()["doing"] == "не пускают")
            .map(|e| e.bot.login.clone())
            .collect();
        for login in newly_rejected {
            if !i.rejected.contains(&login) {
                i.rejected.push(login);
            }
        }
        let alive: Vec<_> = i
            .handles
            .iter()
            .filter(|(_, h)| !h.is_finished())
            .map(|(k, _)| k.clone())
            .collect();
        json!({"running":running(&i),"bots":i.plan.iter().map(|e|{let mut s=e.bot.state();s["alive"]=json!(alive.contains(&e.bot.login));s}).collect::<Vec<_>>(),"rejected":i.rejected})
    }
    pub fn log_since(&self, cursor: u64) -> Value {
        self.log.since(cursor)
    }
    pub fn bot(&self, login: &str, action: &str) -> crate::Result<()> {
        let mut i = self.inner.lock().unwrap();
        let pos = i
            .plan
            .iter()
            .position(|e| e.bot.login == login)
            .ok_or_else(|| anyhow::anyhow!("такого бота в составах нет"))?;
        match action {
            "stop" => i.plan[pos].bot.halt.store(true, Ordering::SeqCst),
            "start" => {
                if i.stop.load(Ordering::Relaxed) {
                    anyhow::bail!("флот остановлен: нажмите «Пуск»")
                }
                if i.handles.get(login).is_some_and(|h| !h.is_finished()) {
                    anyhow::bail!("он уже в игре")
                }
                let entry = &i.plan[pos];
                entry.bot.halt.store(false, Ordering::SeqCst);
                let bot = entry.bot.clone();
                let minutes = entry.minutes;
                let key = login.to_owned();
                let handle = thread::spawn(move || bot.run(minutes));
                i.handles.insert(key, handle);
            }
            _ => anyhow::bail!("неизвестное действие"),
        }
        Ok(())
    }
    pub fn wait(&self) {
        while self.running() {
            thread::sleep(Duration::from_millis(500));
        }
    }
}
fn running(i: &Inner) -> bool {
    i.launcher.as_ref().is_some_and(|h| !h.is_finished())
        || i.handles.values().any(|h| !h.is_finished())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn log_cursor_is_monotonic_and_clamped_when_lines_roll_over() {
        let log = Log::default();
        for n in 0..LOG_LINES + 2 {
            log.add("a", "A", &n.to_string());
        }
        let page = log.since(0);
        assert_eq!(page["next"], LOG_LINES as u64 + 2);
        assert_eq!(page["lines"].as_array().unwrap().len(), LOG_LINES);
        assert_eq!(page["lines"][0]["text"], "2");
        assert_eq!(log.since(u64::MAX)["lines"].as_array().unwrap().len(), 0);
    }
}
