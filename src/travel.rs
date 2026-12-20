//! Movement and interaction in peaceful rooms.
pub mod atlas;
use crate::{
    client::Client,
    world::{Cell, Field, PASSABLE, distance},
};
use serde_json::json;
use std::{collections::HashSet, time::Duration};

fn room_id(c: &Client) -> i64 {
    crate::num(&c.state["room"]["id"]).max(crate::num(&c.state["room"]["room_id"]))
}
fn my_cell(c: &Client) -> Option<Cell> {
    crate::state::my_cell(&c.state)
}
fn can_travel(c: &Client) -> bool {
    !c.state["room_pending"].as_bool().unwrap_or(false)
        && !c.state["fight"].as_bool().unwrap_or(false)
        && !c.state["my_turn"].as_bool().unwrap_or(false)
}
fn busy(c: &Client) -> HashSet<Cell> {
    c.state["objects"]
        .as_object()
        .into_iter()
        .flatten()
        .filter_map(|(_, o)| crate::cell(&o["cell"]).or_else(|| crate::cell(&o["coords"])))
        .collect()
}
fn things(c: &Client, kind: Option<&str>) -> Vec<(String, Cell)> {
    c.state["objects"]
        .as_object()
        .into_iter()
        .flatten()
        .filter_map(|(id, o)| {
            if kind.is_none_or(|k| o["obj_class"] == k || o["kind"] == k) {
                crate::cell(&o["cell"])
                    .or_else(|| crate::cell(&o["coords"]))
                    .map(|p| (id.clone(), p))
            } else {
                None
            }
        })
        .collect()
}

pub fn walk_to(c: &mut Client, target: Cell, stop_next_to: bool) -> crate::Result<bool> {
    if !can_travel(c) {
        return Ok(false);
    }
    let Some(me) = my_cell(c) else {
        return Ok(false);
    };
    let gap = i32::from(stop_next_to);
    if distance(me, target, false) <= gap {
        return Ok(true);
    }
    let mut f = Field::from_room(&c.state["room"]);
    f.blocked = busy(c);
    let Some((path, finish)) = f.path(me, target, None, stop_next_to, false) else {
        return Ok(false);
    };
    if path.is_empty() {
        return Ok(false);
    };
    c.send("CHARSTAND", json!({}))?;
    c.send(
        "CHARMOVE",
        json!({"start":crate::coords(me),"finish":crate::coords(finish),"path":path}),
    )?;
    let moved = c.wait("CHARMOVE", Duration::from_secs(8))?;
    let result = crate::num(&moved["result"]);
    if result != 0 && result != 140 || !can_travel(c) {
        return Ok(false);
    }
    let end = crate::cell(&moved["finish"]).unwrap_or(finish);
    let actual_path = moved["path"].as_str().unwrap_or(&path);
    let animation = (1.5 + actual_path.len() as f64 * 0.55).min(14.0);
    let until = std::time::Instant::now() + Duration::from_secs_f64(animation);
    while std::time::Instant::now() < until {
        if !can_travel(c) {
            return Ok(false);
        }
        let left = until.saturating_duration_since(std::time::Instant::now());
        c.pump(left.min(Duration::from_millis(250)))?;
    }
    c.send("CHARSTOP", json!({"finish":crate::coords(end)}))?;
    let stopped = c.wait("CHARSTOP", Duration::from_secs(2))?;
    let stop_result = crate::num(&stopped["result"]);
    if stop_result != 0 && stop_result != 150 || !can_travel(c) {
        return Ok(false);
    }
    c.state["cell"] = crate::coords(end);
    c.ask_room()?;
    Ok(can_travel(c) && distance(end, target, false) <= gap)
}
pub fn touch(c: &mut Client, id: &str) -> crate::Result<bool> {
    if !can_travel(c) {
        return Ok(false);
    }
    c.send("CHARSTAND", json!({}))?;
    c.send("INTERACT", json!({"id":id}))?;
    let p = c.wait_any(
        &[
            "INTERACT",
            "CHANGEROOM",
            "DIALOGSTART",
            "STARTFIGHT",
            "STARTPLACEMENT",
        ],
        Duration::from_secs(3),
    )?;
    if p["type"] == "CHANGEROOM" {
        c.wait("GETROOM", Duration::from_secs(5))?;
        return Ok(!c.state["room_pending"].as_bool().unwrap_or(true));
    }
    Ok(crate::num(&p["result"]) == 0)
}
pub fn free_cells_near(c: &Client, low: i32, high: i32) -> Vec<Cell> {
    let Some(me) = my_cell(c) else { return vec![] };
    let f = Field::from_room(&c.state["room"]);
    let b = busy(c);
    f.property
        .iter()
        .filter_map(|(p, v)| {
            (*v >= PASSABLE
                && !b.contains(p)
                && distance(me, *p, false) >= low
                && distance(me, *p, false) <= high)
                .then_some(*p)
        })
        .collect()
}
pub fn step_aside(c: &mut Client) -> crate::Result<bool> {
    let Some(p) = free_cells_near(c, 2, 6).into_iter().next() else {
        return Ok(false);
    };
    walk_to(c, p, false)
}
pub fn take_exit(c: &mut Client) -> crate::Result<bool> {
    let old = room_id(c);
    let Some((id, p)) = things(c, Some("exit")).into_iter().next() else {
        return Ok(false);
    };
    if !walk_to(c, p, true)? {
        return Ok(false);
    }
    let _ = touch(c, &id)?;
    for _ in 0..30 {
        if room_id(c) != old {
            return Ok(true);
        }
        c.pump(Duration::from_millis(200))?;
    }
    Ok(room_id(c) != old)
}
pub fn go_to(c: &mut Client, target: i64) -> crate::Result<bool> {
    if target == room_id(c) {
        return Ok(true);
    }
    let chart = atlas::Atlas::embedded();
    let mut hops = 0;
    while room_id(c) != target && hops < 12 && can_travel(c) {
        let Some(step) = chart
            .route(room_id(c), target)
            .and_then(|p| p.into_iter().next())
        else {
            return Ok(false);
        };
        let id = crate::text(&step["id"]);
        let at = crate::cell(&step["at"]).or_else(|| {
            things(c, Some("exit"))
                .into_iter()
                .find(|x| x.0 == id)
                .map(|x| x.1)
        });
        let Some(p) = at else { return Ok(false) };
        let was = room_id(c);
        if !walk_to(c, p, true)? || !touch(c, &id)? {
            return Ok(false);
        }
        for _ in 0..30 {
            if room_id(c) != was {
                break;
            }
            c.pump(Duration::from_millis(200))?;
        }
        if room_id(c) == was {
            return Ok(false);
        }
        hops += 1;
    }
    Ok(room_id(c) == target)
}
pub fn nearest_mob(c: &Client, skip: &[String]) -> Option<(String, Cell)> {
    let me = my_cell(c)?;
    things(c, Some("mob"))
        .into_iter()
        .filter(|x| !skip.contains(&x.0))
        .min_by_key(|x| distance(me, x.1, false))
}
pub fn attack(c: &mut Client, id: &str, p: Cell) -> crate::Result<bool> {
    if !walk_to(c, p, true)? {
        return Ok(false);
    }
    touch(c, id)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn atlas_has_rooms_and_routes() {
        let a = atlas::Atlas::embedded();
        assert!(!a.rooms.is_null());
        let _ = a.name(1);
    }
}
