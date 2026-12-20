use super::abilities::Ability;
use crate::world::{Cell, Field, distance};
pub fn covered(a: &Ability, me: Cell, spot: Cell, enemies: &[Cell]) -> usize {
    if a.aoe_class == "Circle" {
        enemies
            .iter()
            .filter(|&&c| distance(spot, c, true) <= a.aoe_range)
            .count()
    } else if a.aoe_class == "Line" {
        let dx = (spot.0 - me.0).signum();
        let dy = (spot.1 - me.1).signum();
        enemies
            .iter()
            .filter(|&&(x, y)| {
                (1..=a.aoe_range.max(1)).any(|n| (me.0 + dx * n, me.1 + dy * n) == (x, y))
            })
            .count()
    } else {
        enemies.iter().filter(|&&c| c == spot).count()
    }
}
pub fn sight_clear(me: Cell, cell: Cell, busy: &[Cell]) -> bool {
    let (dx, dy) = (cell.0 - me.0, cell.1 - me.1);
    if dx == 0 && dy == 0 {
        return true;
    }
    if dx.abs() >= dy.abs() {
        (me.0.min(cell.0) + 1..me.0.max(cell.0)).all(|x| {
            !busy.contains(&(
                x,
                me.1 + ((dy * (x - me.0)) as f64 / dx as f64 + 0.5) as i32,
            ))
        })
    } else {
        (me.1.min(cell.1) + 1..me.1.max(cell.1)).all(|y| {
            !busy.contains(&(
                me.0 + ((dx * (y - me.1)) as f64 / dy as f64 + 0.5) as i32,
                y,
            ))
        })
    }
}
pub fn aim_points(a: &Ability, me: Cell, enemies: &[Cell], field: Option<&Field>) -> Vec<Cell> {
    let mut spots = Vec::new();
    for &c in enemies {
        spots.push(c);
        if a.aoe_class == "Circle" {
            for (dx, dy) in [(-1, 0), (1, 0), (0, -1), (0, 1)] {
                spots.push((c.0 + dx, c.1 + dy));
            }
        }
    }
    spots.sort();
    spots.dedup();
    spots.retain(|&s| {
        let d = distance(me, s, true);
        d >= a.min_range
            && d <= a.max_range
            && (a.aim_class != "Cross" || me.0 == s.0 || me.1 == s.1)
            && field.is_none_or(|f| f.inside(s))
            && covered(a, me, s, enemies) > 0
    });
    spots.sort_by_key(|&s| (-(covered(a, me, s, enemies) as i32), distance(me, s, true)));
    spots
}
