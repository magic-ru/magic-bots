use serde_json::Value;

#[derive(Clone, Debug, Default)]
pub struct Ability {
    pub id: String,
    pub name: String,
    pub slot: Option<Value>,
    pub min_range: i32,
    pub max_range: i32,
    pub aim_class: String,
    pub aoe_class: String,
    pub aoe_range: i32,
    pub ap: i32,
    pub mp: i32,
    pub rage: i32,
    pub needs_sight: bool,
    pub cooldown: i32,
    pub kind: String,
}
impl Ability {
    pub fn from_value(row: &Value) -> Self {
        let aim = &row["aim"];
        let aoe = &row["aoe"];
        let cost = &row["cost"];
        let param = &row["param"];
        let hostility = row["hostility"].as_str().unwrap_or("");
        let kind = if !param["monster"].is_null() && param["monster"] != false {
            "summon"
        } else if !param["totem"].is_null() && param["totem"] != false {
            "totem"
        } else if hostility == "friendly" {
            "self"
        } else if param["sound"] == "teleport" {
            "teleport"
        } else if hostility == "empty" {
            "place"
        } else {
            "attack"
        };
        let reqs = row["reqs"].as_array().cloned().unwrap_or_default();
        Self {
            id: crate::text(&row["ability_id"]),
            name: row["name"].as_str().unwrap_or("").to_owned(),
            slot: row.get("slot_id").cloned(),
            min_range: crate::num(&aim["min_distance"]) as i32,
            max_range: crate::num(&aim["max_distance"]) as i32,
            aim_class: aim["class"].as_str().unwrap_or("Point").into(),
            aoe_class: aoe["class"].as_str().unwrap_or("Point").into(),
            aoe_range: crate::num(&aoe["max_distance"]) as i32,
            ap: crate::num(&cost["ap"]) as i32,
            mp: crate::num(&cost["mp"]) as i32,
            rage: crate::num(&cost["rage"]) as i32,
            needs_sight: reqs.iter().any(|r| {
                r.as_array()
                    .is_some_and(|a| a.iter().any(|x| x == "direct_sight"))
            }),
            cooldown: crate::num(&row["cooldown"]) as i32,
            kind: kind.into(),
        }
    }
    pub fn offensive(&self) -> bool {
        self.kind == "attack" && self.max_range > 0
    }
}
