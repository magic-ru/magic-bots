//! Combat decisions shared by the bot fleet.
pub mod abilities;
pub mod aiming;
use crate::{
    client::Client,
    world::{Cell, Field, distance, neighbours},
};
use abilities::Ability;
use serde_json::Value;

#[derive(Default)]
pub struct Brain {
    abilities: Vec<Ability>,
    cooling: std::collections::HashMap<String, i32>,
    last_round: i64,
    placed: bool,
}
impl Brain {
    /// Process one bounded combat update. The fleet calls this from its normal tick.
    pub fn tick(
        &mut self,
        client: &mut Client,
        _options: &Value,
        _human: &Value,
        events: &[Value],
    ) -> crate::Result<()> {
        if events.iter().any(|e| e["type"] == "STARTFIGHT") {
            self.last_round = 0;
            self.cooling.clear();
        }
        let state = &client.state;
        if state["fight"].as_bool() == Some(false) && state["battle"].is_null() {
            return Ok(());
        }
        let rows = state["abilities"].as_array().cloned().unwrap_or_default();
        if !rows.is_empty() {
            self.abilities = rows.iter().map(Ability::from_value).collect();
            self.abilities
                .sort_by_key(|a| (-a.cooldown, a.ap, -a.max_range));
        }
        if state["situation"].as_str() == Some("placement") {
            if !self.placed {
                client.send("PLACEFINISH", Value::Object(Default::default()))?;
                self.placed = true;
            }
            return Ok(());
        }
        self.placed = false;
        if state["my_turn"].as_bool() != Some(true) {
            return Ok(());
        }
        let round = crate::num(&state["round"]);
        if events
            .iter()
            .rev()
            .take_while(|e| e["type"] != "CHARROUND")
            .any(|e| {
                (e["type"] == "CHARMOVE" && crate::num(&e["result"]) == 141)
                    || (e["type"] == "CHARABILITY" && crate::num(&e["result"]) != 190)
            })
        {
            client.send("TURNFINISH", serde_json::json!({}))?;
            client.state["my_turn"] = Value::Bool(false);
            return Ok(());
        }
        // A charge can move the caster without a CHARMOVE acknowledgement.
        if events.iter().any(|e| e["type"] == "CHARABILITY") {
            client.request("CHARPOSITION", serde_json::json!({}))?;
            if client.state["my_turn"] != true {
                return Ok(());
            }
        }
        let fresh_turn = round != self.last_round;
        if fresh_turn {
            self.last_round = round;
            for c in self.cooling.values_mut() {
                *c -= 1
            }
            self.cooling.retain(|_, v| *v > 0);
            client.ask_room()?;
        }
        let Some(me) = crate::state::my_cell(&client.state) else {
            // CHARPOSITION can arrive just after the first CHARROUND. Keep the
            // turn open so the next tick can act once the position is known.
            return Ok(());
        };
        let mut field = Field::from_room(&client.state["room"]);
        let objects = client.state["objects"]
            .as_object()
            .cloned()
            .unwrap_or_default();
        let color = client.state["color"].clone();
        let mut foes: Vec<(String, Value, Cell)> = objects
            .into_iter()
            .filter_map(|(id, o)| {
                let kind = o["obj_class"]
                    .as_str()
                    .or_else(|| o["kind"].as_str())
                    .unwrap_or("");
                if kind != "mob" && kind != "person" {
                    return None;
                }
                if !color.is_null() && o["color"] == color {
                    return None;
                }
                if !o["stats"]["hp"].is_null() && crate::num(&o["stats"]["hp"]) <= 0 {
                    return None;
                }
                Some((id, o.clone(), object_cell(&o)?))
            })
            .collect();
        foes.sort_by_key(|(_, o, c)| {
            let distance = distance(me, *c, true);
            (
                target_score(
                    distance,
                    crate::num(&o["stats"]["hp"]),
                    crate::num(&o["stats"]["max_hp"]),
                ),
                distance,
            )
        });
        let Some((_, _, target)) = foes.first() else {
            client.send("TURNFINISH", Value::Object(Default::default()))?;
            client.state["my_turn"] = Value::Bool(false);
            return Ok(());
        };
        let busy: Vec<Cell> = client.state["objects"]
            .as_object()
            .into_iter()
            .flat_map(|m| m.values())
            .filter(|o| o["stats"]["hp"].is_null() || crate::num(&o["stats"]["hp"]) > 0)
            .filter_map(object_cell)
            .collect();
        field.blocked.extend(busy.iter().copied());
        let (ap, mp, rage) = (
            crate::num(&client.state["stats"]["ap"]) as i32,
            crate::num(&client.state["stats"]["mp"]) as i32,
            crate::num(&client.state["stats"]["rage"]) as i32,
        );
        let enemy_cells: Vec<Cell> = foes.iter().map(|x| x.2).collect();
        for kind in ["summon", "totem"] {
            let ability = self
                .abilities
                .iter()
                .find(|a| a.kind == kind && self.available(a, ap, mp, rage))
                .cloned();
            if let Some(a) = ability {
                let mut spots: Vec<Cell> = neighbours(me, false)
                    .into_iter()
                    .filter(|c| field.free(*c) && !busy.contains(c))
                    .collect();
                spots.sort_by_key(|c| {
                    let d = distance(*c, *target, true);
                    if kind == "summon" { d } else { -d }
                });
                if let Some(c) = spots.first() {
                    return self.cast(client, &a, *c);
                }
            }
        }
        let mut best: Option<(usize, i32, i32, String, Cell, Option<Value>)> = None;
        for a in &self.abilities {
            if !a.offensive()
                || a.ap > ap
                || a.mp > mp
                || a.rage > rage
                || self.cooling.get(&a.id).copied().unwrap_or(0) > 0
            {
                continue;
            }
            if let Some(spot) = aiming::aim_points(a, me, &enemy_cells, Some(&field))
                .into_iter()
                .find(|&s| !a.needs_sight || aiming::sight_clear(me, s, &busy))
            {
                let hits = aiming::covered(a, me, spot, &enemy_cells);
                let mark = (hits, a.cooldown, -a.ap, a.id.clone(), spot, a.slot.clone());
                if best
                    .as_ref()
                    .is_none_or(|b| (mark.0, mark.1, mark.2) > (b.0, b.1, b.2))
                {
                    best = Some(mark)
                }
            }
        }
        if let Some((_, cd, _, id, spot, slot)) = best {
            let mut body = serde_json::json!({"ability_id":id,"coords":crate::coords(spot)});
            if let Some(s) = slot {
                body["slot_id"] = s
            }
            client.send("CHARABILITY", body)?;
            if cd > 0 {
                self.cooling.insert(id, cd);
            }
            return Ok(());
        } else if mp > 0 {
            let reach = self
                .abilities
                .iter()
                .filter(|a| a.offensive())
                .map(|a| a.max_range)
                .max()
                .unwrap_or(1);
            if let Some((path, end)) = field
                .path(me, *target, Some(mp as usize), true, true)
                .filter(|(_, end)| *end != me)
            {
                client.send("CHARMOVE",serde_json::json!({"start":crate::coords(me),"finish":crate::coords(end),"path":path}))?;
                return Ok(());
            } else if distance(me, *target, true) > reach {
                let ability = self
                    .abilities
                    .iter()
                    .find(|a| a.kind == "teleport" && self.available(a, ap, mp, rage))
                    .cloned();
                if let Some(a) = ability {
                    let mut cells: Vec<Cell> = field
                        .property
                        .iter()
                        .filter(|(c, v)| {
                            **v >= 2
                                && **c != me
                                && !busy.contains(c)
                                && distance(me, **c, true) <= a.max_range
                        })
                        .map(|(c, _)| *c)
                        .collect();
                    cells.sort_by_key(|c| distance(*c, *target, true));
                    if let Some(c) = cells.first() {
                        return self.cast(client, &a, *c);
                    }
                }
            }
        } else {
            if distance(me, *target, true) > 2 {
                let a = self
                    .abilities
                    .iter()
                    .find(|a| a.kind == "place" && self.available(a, ap, mp, rage))
                    .cloned();
                if let Some(a) = a {
                    if let Some(c) = neighbours(me, true)
                        .into_iter()
                        .filter(|c| field.free(*c))
                        .min_by_key(|c| distance(*c, *target, true))
                    {
                        return self.cast(client, &a, c);
                    }
                }
            }
            let a = self
                .abilities
                .iter()
                .find(|a| a.kind == "self" && self.available(a, ap, mp, rage))
                .cloned();
            if let Some(a) = a {
                return self.cast(client, &a, me);
            }
        }
        client.send("TURNFINISH", Value::Object(Default::default()))?;
        client.state["my_turn"] = Value::Bool(false);
        Ok(())
    }

    fn available(&self, a: &Ability, ap: i32, mp: i32, rage: i32) -> bool {
        self.cooling.get(&a.id).copied().unwrap_or(0) <= 0
            && a.ap <= ap
            && a.mp <= mp
            && a.rage <= rage
    }
    fn cast(&mut self, client: &mut Client, a: &Ability, cell: Cell) -> crate::Result<()> {
        let mut body = serde_json::json!({"ability_id":a.id,"coords":crate::coords(cell)});
        if let Some(s) = a.slot.clone() {
            body["slot_id"] = s
        }
        client.send("CHARABILITY", body)?;
        self.cooling.insert(a.id.clone(), a.cooldown.max(1));
        Ok(())
    }
}

fn target_score(distance: i32, hp: i64, max_hp: i64) -> i64 {
    let health_penalty = if hp > 0 && max_hp > 0 {
        hp.saturating_mul(4000) / max_hp
    } else {
        4000
    };
    i64::from(distance) * 1000 + health_penalty
}

fn object_cell(o: &Value) -> Option<Cell> {
    crate::cell(&o["coords"])
        .or_else(|| crate::cell(&o["cell"]))
        .or_else(|| crate::cell(o))
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ability_classifies_and_reads_costs() {
        let a = Ability::from_value(
            &serde_json::json!({"ability_id":23,"name":"bolt","aim":{"max_distance":7},"cost":{"ap":2,"rage":1},"hostility":"hostile","cooldown":4}),
        );
        assert_eq!(a.id, "23");
        assert_eq!(a.kind, "attack");
        assert_eq!(a.max_range, 7);
        assert_eq!(a.ap, 2);
        assert!(a.offensive());
    }
    #[test]
    fn circle_prefers_spot_covering_multiple_enemies() {
        let a = Ability::from_value(
            &serde_json::json!({"ability_id":1,"aim":{"max_distance":8},"aoe":{"class":"Circle","max_distance":1}}),
        );
        let points = aiming::aim_points(&a, (2, 2), &[(4, 2), (4, 3)], None);
        assert_eq!(aiming::covered(&a, (2, 2), points[0], &[(4, 2), (4, 3)]), 2);
    }

    #[test]
    fn target_score_prioritizes_distance_and_then_missing_health() {
        // A one-cell advantage outweighs a modest health difference.
        assert!(target_score(2, 100, 100) <= target_score(3, 75, 100));
        // At equal range, the wounded target is preferred.
        assert!(target_score(2, 50, 100) < target_score(2, 100, 100));
    }
}
