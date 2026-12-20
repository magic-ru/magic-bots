use crate::{client::Client, travel};
use anyhow::Result;
use rand::Rng;
use serde_json::Value;
use std::time::{Duration, Instant};

pub struct Wandering {
    pause: (f64, f64),
    spread: i32,
    roam: bool,
    spread_left: Option<i32>,
    due: Instant,
}
impl Wandering {
    pub fn new(options: &Value) -> Self {
        let p = &options["wander"]["pause"];
        let pause = (
            p.get(0).and_then(Value::as_f64).unwrap_or(8.0),
            p.get(1).and_then(Value::as_f64).unwrap_or(20.0),
        );
        let roam = options["wander"]["roam"].as_bool().unwrap_or(true);
        let spread = options["wander"]["spread"]
            .as_i64()
            .unwrap_or(3)
            .clamp(0, 100) as i32;
        Self {
            pause,
            spread,
            roam,
            spread_left: None,
            due: Instant::now(),
        }
    }
    pub fn reset(&mut self) {
        self.spread_left = None;
        self.due = Instant::now();
    }
    pub fn tick(&mut self, client: &mut Client) -> Result<()> {
        if client.state["fight"].as_bool().unwrap_or(false)
            || client.state["my_turn"].as_bool().unwrap_or(false)
        {
            return Ok(());
        }
        if Instant::now() < self.due {
            return Ok(());
        }
        if self.spread_left.is_none() {
            self.spread_left = Some(if self.roam && self.spread > 0 {
                rand::thread_rng().gen_range(1..=self.spread)
            } else {
                0
            });
        }
        if self.spread_left.unwrap_or(0) > 0 {
            if travel::take_exit(client)? {
                self.spread_left = Some(self.spread_left.unwrap() - 1);
                self.due = Instant::now() + Duration::from_secs(3);
                return Ok(());
            }
            self.spread_left = Some(0);
        }
        let job = rand::thread_rng().gen_range(0..10);
        if self.roam && job >= 8 {
            let _ = travel::take_exit(client)?;
        } else if job < 4 {
            let folk: Vec<_> = client.state["objects"]
                .as_object()
                .into_iter()
                .flat_map(|o| o.iter())
                .filter(|(_, v)| matches!(v["obj_class"].as_str(), Some("npc" | "activeobject")))
                .filter_map(|(id, v)| crate::cell(&v["coords"]).map(|cell| (id.clone(), cell)))
                .collect();
            if !folk.is_empty() {
                let i = rand::thread_rng().gen_range(0..folk.len());
                let (id, cell) = &folk[i];
                if travel::walk_to(client, *cell, true)? {
                    let _ = travel::touch(client, id)?;
                }
            }
        } else if let Some(cell) = travel::free_cells_near(client, 2, 8).into_iter().next() {
            let _ = travel::walk_to(client, cell, false)?;
        }
        let pause = rand::thread_rng()
            .gen_range(self.pause.0.min(self.pause.1)..=self.pause.0.max(self.pause.1));
        self.due = Instant::now() + Duration::from_secs_f64(pause);
        Ok(())
    }
}
