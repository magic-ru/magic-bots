use std::{
    collections::HashMap,
    sync::Mutex,
    time::{Duration, Instant},
};

const WAITER_STALE: Duration = Duration::from_secs(30);

#[derive(Clone, Debug)]
struct Waiter {
    uid: String,
    world: String,
    since: Instant,
    seen: Instant,
    free: bool,
}

#[derive(Default)]
struct State {
    waiting: HashMap<String, Waiter>,
    callers: HashMap<String, (String, Instant)>,
    beaten: HashMap<String, (Instant, Instant)>,
}

/// Process-wide coordination for bots gathering at dungeon entrances.
#[derive(Default)]
pub struct Party {
    state: Mutex<State>,
}

impl Party {
    /// Register a bot waiting at an entrance. Returns seconds already waiting.
    pub fn wait(&self, login: &str, uid: &str, world: &str, free: bool) -> f64 {
        let now = Instant::now();
        let mut state = self.state.lock().unwrap_or_else(|e| e.into_inner());
        let replace = state.waiting.get(login).is_none_or(|w| w.world != world);
        if replace {
            state.waiting.insert(
                login.to_owned(),
                Waiter {
                    uid: uid.to_owned(),
                    world: world.to_owned(),
                    since: now,
                    seen: now,
                    free,
                },
            );
        } else if let Some(w) = state.waiting.get_mut(login) {
            w.uid = uid.to_owned();
            w.free = free;
            w.seen = now;
        }
        state.waiting[login]
            .seen
            .duration_since(state.waiting[login].since)
            .as_secs_f64()
    }

    pub fn gone(&self, login: &str) {
        let mut state = self.state.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(w) = state.waiting.remove(login) {
            if state
                .callers
                .get(&w.world)
                .is_some_and(|(caller, _)| caller == login)
            {
                state.callers.remove(&w.world);
            }
        }
    }

    /// Available same-world bots, excluding stale waiters and this bot.
    pub fn mates(&self, login: &str) -> Vec<(String, String)> {
        let now = Instant::now();
        let state = self.state.lock().unwrap_or_else(|e| e.into_inner());
        let Some(mine) = state
            .waiting
            .get(login)
            .filter(|w| now.duration_since(w.seen) < WAITER_STALE)
        else {
            return Vec::new();
        };
        state
            .waiting
            .iter()
            .filter(|(name, w)| {
                name.as_str() != login
                    && w.world == mine.world
                    && w.free
                    && now.duration_since(w.seen) < WAITER_STALE
            })
            .map(|(name, w)| (name.clone(), w.uid.clone()))
            .collect()
    }

    /// Atomically elect one caller per world, refreshing its 15 second lease.
    pub fn calling(&self, login: &str) -> bool {
        let now = Instant::now();
        let mut state = self.state.lock().unwrap_or_else(|e| e.into_inner());
        let Some(waiter) = state
            .waiting
            .get(login)
            .filter(|w| now.duration_since(w.seen) < WAITER_STALE)
        else {
            return false;
        };
        let world = waiter.world.clone();
        if state.callers.get(&world).is_some_and(|(owner, at)| {
            owner != login && now.duration_since(*at) < Duration::from_secs(15)
        }) {
            return false;
        }
        state.callers.insert(world, (login.to_owned(), now));
        true
    }

    pub fn mark_beaten(&self, key: &str, keep: Duration) {
        let now = Instant::now();
        let mut state = self.state.lock().unwrap_or_else(|e| e.into_inner());
        state.beaten.retain(|_, (_, expires)| now <= *expires);
        state.beaten.insert(key.to_owned(), (now, now + keep));
    }

    pub fn is_beaten(&self, key: &str, since: Instant) -> bool {
        let now = Instant::now();
        let mut state = self.state.lock().unwrap_or_else(|e| e.into_inner());
        match state.beaten.get(key).copied() {
            Some((at, expires)) if now <= expires => at >= since,
            Some(_) => {
                state.beaten.remove(key);
                false
            }
            None => false,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn coordinates_waiters_and_single_caller() {
        let p = Party::default();
        p.wait("a", "1", "d", true);
        p.wait("b", "2", "d", true);
        assert_eq!(p.mates("a"), vec![("b".into(), "2".into())]);
        assert!(p.calling("a"));
        assert!(!p.calling("b"));
        p.gone("a");
        assert!(p.calling("b"));
    }
    #[test]
    fn beaten_is_scoped_to_raid_start() {
        let p = Party::default();
        let start = Instant::now();
        p.mark_beaten("world/group/1", Duration::from_secs(600));
        assert!(p.is_beaten("world/group/1", start));
        assert!(!p.is_beaten("other", start));
    }
}
