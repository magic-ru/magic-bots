//! Isometric world and battle grid path finding.
use serde_json::Value;
use std::collections::{HashMap, HashSet, VecDeque};

pub type Cell = (i32, i32);
pub const ROW: i32 = 37;
pub const PASSABLE: i64 = 2;
const STEPS: [(i32, i32); 8] = [
    (-1, -1),
    (0, -1),
    (1, -1),
    (1, 0),
    (1, 1),
    (0, 1),
    (-1, 1),
    (-1, 0),
];
const BACK: [(i32, i32); 8] = [
    (-1, 0),
    (1, 0),
    (0, -1),
    (0, 1),
    (-1, -1),
    (1, 1),
    (-1, 1),
    (1, -1),
];

pub fn distance(a: Cell, b: Cell, straight: bool) -> i32 {
    let (x, y) = ((a.0 - b.0).abs(), (a.1 - b.1).abs());
    if straight { x + y } else { x.max(y) }
}
pub fn neighbours(c: Cell, straight: bool) -> Vec<Cell> {
    let codes: &[usize] = if straight {
        &[1, 3, 5, 7]
    } else {
        &[0, 1, 2, 3, 4, 5, 6, 7]
    };
    codes
        .iter()
        .map(|&i| (c.0 + STEPS[i].0, c.1 + STEPS[i].1))
        .collect()
}
pub struct Field {
    pub width: i32,
    pub height: i32,
    pub blocked: HashSet<Cell>,
    pub property: HashMap<Cell, i64>,
}
impl Field {
    pub fn from_room(room: &Value) -> Self {
        let mut f = Self {
            width: 0,
            height: 0,
            blocked: HashSet::new(),
            property: HashMap::new(),
        };
        let Some(s) = room["map"].as_str() else {
            return f;
        };
        let mut n = 0i32;
        for chunk in s.split(';') {
            if chunk.is_empty() {
                break;
            }
            let mut p = chunk.split(':');
            let Some(v) = p.next().and_then(|x| x.parse::<i64>().ok()) else {
                break;
            };
            let count = p.next().map(|x| x.parse::<i32>().unwrap_or(1)).unwrap_or(1);
            if count <= 0 {
                break;
            }
            for _ in 0..count {
                let y = n / ROW;
                let r = n % ROW;
                let x = if y % 2 == 0 { r } else { ROW - r - 1 };
                f.property.insert((x, y), v);
                f.width = f.width.max(x + 1);
                f.height = f.height.max(y + 1);
                n += 1;
            }
        }
        f
    }
    pub fn inside(&self, c: Cell) -> bool {
        c.0 >= 0
            && c.1 >= 0
            && c.0 < (if self.width == 0 { ROW } else { self.width })
            && c.1 < (if self.height == 0 { ROW } else { self.height })
    }
    pub fn free(&self, c: Cell) -> bool {
        self.inside(c)
            && !self.blocked.contains(&c)
            && (self.property.is_empty() || self.property.get(&c).copied().unwrap_or(0) >= PASSABLE)
    }
    pub fn path(
        &self,
        start: Cell,
        goal: Cell,
        limit: Option<usize>,
        stop_next_to: bool,
        straight: bool,
    ) -> Option<(String, Cell)> {
        if start == goal && !stop_next_to {
            return Some((String::new(), start));
        }
        if !self.inside(start) || !self.inside(goal) || (!stop_next_to && !self.free(goal)) {
            return None;
        }
        let mut wave = HashMap::from([(start, 0usize)]);
        let mut q = VecDeque::from([start]);
        let mut reached = None;
        while let Some(c) = q.pop_front() {
            if (stop_next_to && distance(c, goal, straight) == 1) || (!stop_next_to && c == goal) {
                reached = Some(c);
                break;
            }
            for n in neighbours(c, straight) {
                if !wave.contains_key(&n) && self.free(n) {
                    wave.insert(n, wave[&c] + 1);
                    q.push_back(n)
                }
            }
        }
        let mut c = reached?;
        let mut route = Vec::new();
        while c != start {
            let d = wave[&c];
            let mut prev = None;
            for &(dx, dy) in if straight { &BACK[..4] } else { &BACK[..] } {
                let p = (c.0 + dx, c.1 + dy);
                if wave.get(&p).is_some_and(|v| *v < d) {
                    prev = Some(p);
                    break;
                }
            }
            let p = prev?;
            let delta = (c.0 - p.0, c.1 - p.1);
            route.push(STEPS.iter().position(|x| *x == delta)? as u8);
            c = p;
        }
        route.reverse();
        if let Some(l) = limit {
            route.truncate(l)
        }
        let mut end = start;
        let s = route
            .into_iter()
            .map(|i| {
                end = (end.0 + STEPS[i as usize].0, end.1 + STEPS[i as usize].1);
                char::from(b'0' + i)
            })
            .collect();
        Some((s, end))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn zigzag_map_and_path() {
        let f = Field::from_room(&serde_json::json!({"map":"2:111"}));
        assert_eq!(f.property[&(36, 0)], 2);
        assert_eq!(f.property[&(36, 1)], 2);
        assert_eq!(f.path((0, 0), (2, 2), None, false, false).unwrap().0, "44");
    }
    #[test]
    fn terrain_and_occupancy_are_per_field() {
        let mut a = Field::from_room(&serde_json::json!({"map":"2:111"}));
        let b = Field::from_room(&serde_json::json!({"map":"2:111"}));
        a.blocked.insert((1, 0));
        a.property.insert((0, 1), 0);
        assert!(a.path((0, 0), (2, 0), None, false, true).is_none());
        assert_eq!(b.path((0, 0), (2, 0), None, false, true).unwrap().0, "33");
        assert_eq!(b.path((0, 0), (2, 1), None, false, false).unwrap().0, "43");
    }
    #[test]
    fn changed_terrain_is_respected() {
        let open = Field::from_room(&serde_json::json!({"map":"2:3"}));
        let blocked = Field::from_room(&serde_json::json!({"map":"2;0;2"}));
        assert!(open.free((1, 0)));
        assert!(!blocked.free((1, 0)));
    }
    #[test]
    fn limits_and_adjacency() {
        let f = Field::from_room(&serde_json::json!({"map":"2:200"}));
        assert_eq!(
            f.path((0, 0), (4, 0), Some(2), false, true).unwrap().1,
            (2, 0)
        );
        assert_eq!(f.path((0, 0), (2, 0), None, true, true).unwrap().1, (1, 0));
    }
}
