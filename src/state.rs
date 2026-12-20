use serde_json::{Value, json};

pub fn initial() -> Value {
    json!({"uid":null,"char":{},"stats":{},"objects":{},"cell":null,"color":null,"room":{},"room_pending":false,"room_target":null,"abilities":[],"situation":"normal","my_turn":false,"fight":false,"interact":0,"interact_n":0,"room_n":0,"info_n":0,"stats_n":0,"pos_n":0,"group":{},"invited":null,"resting":false,"items":[],"inventory":{},"inventory_balances":{},"place_left":0.0,"round":0,"turn_of":"","battle":"","used":0,"healing":1.0})
}

/// Absorb one decoded server packet. Packet fields are the packet kind and its body.
pub fn absorb(state: &mut Value, packet: &Value) {
    let kind = packet["type"]
        .as_str()
        .or_else(|| packet["kind"].as_str())
        .or_else(|| packet["tag"].as_str())
        .unwrap_or("");
    let data = packet
        .get("data")
        .filter(|v| v.is_object())
        .unwrap_or(packet);
    match kind {
        "GETROOM" | "GETROOMOBJECTS" => {
            let partial = kind == "GETROOMOBJECTS";
            if remember_room(state, data, partial) && !partial {
                inc(state, "room_n");
            }
        }
        "OBJARRIVE" | "OBJAPPEAR" => remember_object(state, data, None),
        "OBJMOVE" => {
            let key = object_key(state, data.get("obj_id").or(data.get("id")));
            if let Some(cell) = cell(data.get("finish"))
                && let Some(obj) = state["objects"].get_mut(&key)
            {
                obj["coords"] = crate::coords(cell);
            }
        }
        "OBJABILITY" => absorb_stats(state, data),
        "OBJLEAVE" => {
            let key = object_key(state, data.get("obj_id").or(data.get("id")));
            state["objects"].as_object_mut().map(|m| m.remove(&key));
        }
        "OBJSTATS" => update_stats(state, data.get("id"), data.get("stats")),
        "CHANGEROOM" => {
            state["room"] = json!({});
            state["room_pending"] = json!(true);
            state["room_target"] = data.get("room_id").cloned().unwrap_or(Value::Null);
            state["objects"] = json!({});
            state["cell"] = Value::Null;
            if let Some(m) = state["char"].as_object_mut() {
                m.remove("coords");
                m.remove("x");
                m.remove("y");
            }
            state["my_turn"] = json!(false);
            state["turn_of"] = json!("");
            state["battle"] = json!("");
            state["battle_class"] = Value::Null;
            state["place_left"] = json!(0);
        }
        "STARTPLACEMENT" => set_if(state, "color", data.get("color")),
        "STARTFIGHT" => {
            start_battle(state);
            state["my_turn"] = json!(false);
            state["round"] = json!(0);
            state["place_left"] = json!(0);
            set_if(state, "color", data.get("color"));
        }
        "ENDFIGHT" => {
            end_battle(state);
            state["objects"] = json!({});
        }
        "CHARROUND" => {
            state["my_turn"] = json!(true);
            inc(state, "round");
        }
        "MOBROUND" => {
            state["my_turn"] = json!(false);
            state["turn_of"] = json!(data["id"].as_str().unwrap_or(""));
        }
        "TURNFINISH" if crate::num(&data["result"]) == 200 => state["my_turn"] = json!(false),
        "GETSPELLBOOK" => {
            let rows = data
                .get("abilities")
                .or(data.get("spells"))
                .and_then(Value::as_array);
            if rows.is_some_and(|x| !x.is_empty()) {
                state["abilities"] = json!(rows.unwrap());
            }
        }
        "GETCHARINFO" => remember_self(state, &data["char"]),
        "GROUPINFO" => remember_group(state, data),
        "INVENTORY" | "INVENTORY_USABLE" | "INVENTORY_ITEM_ADD" => {
            remember_inventory(state, kind, data)
        }
        "ITEMUSE" => state["used"] = json!(crate::num(&data["result"])),
        "CHARREST" if result_is(data, "result", &[0, 340]) => {
            state["resting"] = json!(true);
            let rate = number(&data["healingrate"]);
            if rate >= 0.0 {
                state["healing"] = json!(rate);
            }
        }
        "CHARSTAND" if result_is(data, "result", &[0, 350]) => state["resting"] = json!(false),
        "STATSSET" => {
            if data["stats"].is_object() {
                merge(&mut state["stats"], &data["stats"]);
                inc(state, "stats_n");
            }
        }
        "LEAVEGROUP" if result_is(data, "result", &[0]) => state["group"] = json!({}),
        "JOINCONFIRMSHOW" => {
            if let Some(uid) = person_uid(data.get("id")) {
                state["invited"] = json!({"uid":uid,"name":data["name"].as_str().unwrap_or("")});
            }
        }
        "GETBATTLEINFO" => remember_battle(state, data),
        "INTERACT" => {
            state["interact"] = json!(crate::num(&data["result"]));
            inc(state, "interact_n");
        }
        "CHARPOSITION" if !state["room_pending"].as_bool().unwrap_or(false) => {
            if let Some(c) = cell(Some(data)) {
                state["cell"] = crate::coords(c);
                inc(state, "pos_n");
            }
        }
        "CHARSTOP"
            if !state["room_pending"].as_bool().unwrap_or(false)
                && crate::num(&data["result"]) == 151 => {}
        "CHARMOVE"
            if !state["room_pending"].as_bool().unwrap_or(false)
                && (data["obj_id"].is_null() || is_self(state, &data["obj_id"])) =>
        {
            let r = crate::num(&data["result"]);
            if (r == 0 || r == 140)
                && let Some(c) = cell(Some(&data["finish"]))
            {
                state["cell"] = crate::coords(c);
            }
        }
        _ => {}
    }
}

pub fn my_cell(state: &Value) -> Option<(i32, i32)> {
    if state["room_pending"].as_bool() == Some(true) {
        None
    } else {
        cell(Some(&state["cell"])).or_else(|| cell(Some(&state["char"])))
    }
}
pub fn foes(state: &Value) -> Vec<Value> {
    state["objects"].as_object().into_iter().flat_map(|m|m.values()).filter(|o|o["obj_class"]=="mob" && cell(Some(o)).is_some() && !(state["color"].is_string()&&o["color"]==state["color"]) && (o["stats"]["hp"].is_null()||crate::num(&o["stats"]["hp"])>0)).map(|o|json!({"name":o["name"].as_str().unwrap_or("моб"),"hp":o["stats"]["hp"],"max_hp":if crate::num(&o["stats"]["max_hp"])==0{Value::Null}else{o["stats"]["max_hp"].clone()}})).collect()
}

pub fn summary(state: &Value) -> Value {
    let members = state["group"]["members"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    let uid = crate::text(&state["uid"]);
    let turn = turn_name(state);
    json!({
        "name": state["char"]["name"],
        "level": state["stats"]["level"], "hp": state["stats"]["hp"], "max_hp": state["stats"]["max_hp"],
        "where": state["room"]["name"], "fight": state["fight"].as_bool().unwrap_or(false),
        "group": members.len(), "leads": state["group"]["leader"].as_str().is_some_and(|x| x == uid),
        "resting": state["resting"].as_bool().unwrap_or(false), "round": state["round"],
        "turn": if state["fight"].as_bool().unwrap_or(false) {turn} else {String::new()},
        "battle": if state["fight"].as_bool().unwrap_or(false) {state["battle"].clone()} else {Value::Null},
        "ap": state["stats"]["ap"], "max_ap": state["stats"]["max_ap"], "mp": state["stats"]["mp"],
        "foes": if state["fight"].as_bool().unwrap_or(false) {foes(state)} else {Vec::<Value>::new()}
    })
}
fn turn_name(state: &Value) -> String {
    if state["my_turn"].as_bool() == Some(true) {
        return "я".into();
    }
    let who = state["turn_of"].as_str().unwrap_or("");
    if who.is_empty() {
        return String::new();
    }
    if person_uid(Some(&json!(who))).as_deref() == state["uid"].as_str() {
        return "я".into();
    }
    let tail = who.split_once('-').map(|x| x.1).unwrap_or(who);
    state["objects"]
        .get(who)
        .or_else(|| state["objects"].get(tail))
        .and_then(|o| o["name"].as_str())
        .unwrap_or(who)
        .into()
}

fn remember_room(s: &mut Value, d: &Value, partial: bool) -> bool {
    let room = d.get("room").filter(|x| x.is_object()).unwrap_or(d);
    if !room.is_object()
        || !(room.get("room_id").is_some()
            || room.get("map").is_some()
            || room.get("name").is_some()
            || room.get("objects").is_some())
    {
        return false;
    }
    let Some(rows) = room.get("objects").or_else(|| d.get("objects")) else {
        return false;
    };
    if !(rows.is_array() || rows.is_object()) {
        return false;
    }
    let room_id = room.get("room_id");
    if !s["room_target"].is_null()
        && room_id.is_some()
        && crate::text(&s["room_target"]) != crate::text(room_id.unwrap())
    {
        return false;
    }
    // The wire protocol is inconsistent about whether room ids are numbers or
    // strings. Treat equivalent textual ids as the same room so a partial
    // object refresh does not discard the full room snapshot.
    let partial_merge = partial
        && (room_id.is_none()
            || s["room"]
                .get("room_id")
                .is_some_and(|old| crate::text(room_id.unwrap()) == crate::text(old))
            || (s["room_pending"] == true
                && s.get("room_target")
                    .filter(|target| !target.is_null())
                    .is_some_and(|target| crate::text(room_id.unwrap()) == crate::text(target))));
    if partial_merge {
        merge(&mut s["room"], room);
        let old = s["objects"].as_object().cloned().unwrap_or_default();
        s["objects"] = Value::Object(
            old.into_iter()
                .filter(|(_, o)| crate::num(&o["static"]) == 1)
                .collect(),
        );
    } else {
        s["room"] = room.clone();
        s["objects"] = json!({});
    }
    if let Some(m) = rows.as_object() {
        for (k, v) in m {
            remember_object(s, v, Some(k));
        }
    } else if let Some(a) = rows.as_array() {
        for v in a {
            remember_object(s, v, None);
        }
    }
    if partial_merge {
        s["room"]["objects"] = json!(
            s["objects"]
                .as_object()
                .unwrap()
                .values()
                .collect::<Vec<_>>()
        );
    } else {
        s["room_pending"] = json!(false);
        if room_id.is_some() {
            s["room_target"] = Value::Null;
        }
        if room["mode"] == "battle" {
            start_battle(s)
        } else if room["mode"] == "normal" {
            end_battle(s)
        }
    }
    true
}
fn remember_object(s: &mut Value, row: &Value, fallback: Option<&str>) {
    if !row.is_object() {
        return;
    }
    let id = row
        .get("id")
        .or(row.get("obj_id"))
        .filter(|v| match v {
            Value::String(x) => !x.is_empty(),
            Value::Number(_) => true,
            _ => false,
        })
        .map(crate::text)
        .or_else(|| fallback.map(str::to_string));
    if let Some(id) = id {
        s["objects"][id] = row.clone();
    }
}
fn is_self(s: &Value, id: &Value) -> bool {
    person_uid(Some(id)).is_some() && person_uid(Some(id)) == s["uid"].as_str().map(str::to_string)
}
fn object_key(s: &Value, id: Option<&Value>) -> String {
    let k = id.map(crate::text).unwrap_or_default();
    if s["objects"].get(&k).is_some() {
        return k;
    }
    let alt = if let Some(x) = k.strip_prefix("person-") {
        x.to_string()
    } else {
        format!("person-{k}")
    };
    if s["objects"].get(&alt).is_some() {
        alt
    } else {
        k
    }
}
fn absorb_stats(s: &mut Value, v: &Value) {
    if let Some(id) = v.get("id") {
        update_stats(s, Some(id), v.get("stats"));
    }
    match v {
        Value::Object(m) => {
            for x in m.values() {
                absorb_stats(s, x)
            }
        }
        Value::Array(a) => {
            for x in a {
                absorb_stats(s, x)
            }
        }
        _ => {}
    }
}
fn update_stats(s: &mut Value, id: Option<&Value>, stats: Option<&Value>) {
    if let Some(st) = stats.filter(|x| x.is_object() && !x.as_object().unwrap().is_empty()) {
        if person_uid(id) == s["uid"].as_str().map(str::to_string) {
            merge(&mut s["stats"], st);
        }
        let key = object_key(s, id);
        if let Some(obj) = s["objects"].get_mut(key) {
            if !obj["stats"].is_object() {
                obj["stats"] = json!({});
            }
            merge(&mut obj["stats"], st);
        }
    }
}
fn remember_self(s: &mut Value, c: &Value) {
    if !c.is_object() {
        return;
    }
    if !s["uid"].is_null()
        && !c["id"].is_null()
        && person_uid(c.get("id")) != s["uid"].as_str().map(str::to_string)
    {
        return;
    }
    if c["stats"].is_object() {
        merge(&mut s["stats"], &c["stats"])
    }
    if c["abilities"].as_array().is_some_and(|a| !a.is_empty()) {
        s["abilities"] = c["abilities"].clone();
    }
    let mut char = c.clone();
    if s["room_pending"].as_bool() == Some(true)
        && let Some(m) = char.as_object_mut()
    {
        m.remove("coords");
        m.remove("x");
        m.remove("y");
    }
    s["char"] = char;
    if c.get("color").is_some() {
        s["color"] = c["color"].clone()
    }
    if s["cell"].is_null()
        && !s["room_pending"].as_bool().unwrap_or(false)
        && let Some(x) = cell(Some(c))
    {
        s["cell"] = crate::coords(x)
    }
    inc(s, "info_n");
}
fn remember_group(s: &mut Value, d: &Value) {
    let Some(rows) = d["members"].as_array() else {
        return;
    };
    let mut members = Vec::<String>::new();
    for row in rows {
        if let Some(id) = person_uid(row.get("id"))
            && !members.contains(&id)
        {
            members.push(id)
        }
    }
    if !rows.is_empty() && members.is_empty() {
        return;
    }
    let leader =
        person_uid(d.get("leader")).or_else(|| s["group"]["leader"].as_str().map(str::to_string));
    let leader = leader.filter(|x| members.contains(x));
    s["group"] = json!({"leader":leader,"members":members});
}

fn remember_inventory(s: &mut Value, kind: &str, d: &Value) {
    if d.get("result").is_some() && crate::num(&d["result"]) != 250 {
        return;
    }
    let rows = d.get("items").cloned().unwrap_or(json!([]));
    let items: Vec<Value> = if let Some(a) = rows.as_array() {
        a.iter().filter(|x| x.is_object()).cloned().collect()
    } else if let Some(m) = rows.as_object() {
        m.values().filter(|x| x.is_object()).cloned().collect()
    } else {
        return;
    };
    if kind == "INVENTORY_USABLE" {
        s["items"] = json!(items);
        return;
    }
    if kind == "INVENTORY" {
        s["inventory"] = json!({});
    }
    for row in items {
        let id = match &row["item_id"] {
            Value::String(x) => x.clone(),
            Value::Number(x) => x.to_string(),
            _ => String::new(),
        };
        if !id.is_empty() {
            s["inventory"][id] = row;
        }
    }
    for k in ["money", "honour", "real"] {
        if let Some(v) = d.get(k) {
            s["inventory_balances"][k] = v.clone()
        }
    }
}

fn remember_battle(s: &mut Value, d: &Value) {
    if !s["room_target"].is_null()
        && !d["room_id"].is_null()
        && crate::text(&s["room_target"]) != crate::text(&d["room_id"])
    {
        return;
    }
    if let Some(id) = d["battle_id"].as_str() {
        s["battle"] = json!(id)
    }
    s["battle_class"] = d["class"].clone();
    match d["status"].as_str() {
        Some("fight") => {
            start_battle(s);
            s["place_left"] = json!(0)
        }
        Some("placement") => {
            start_battle(s);
            s["situation"] = json!("placement");
            s["place_left"] = json!(number(&d["place_timeout"]).max(0.0))
        }
        _ => {}
    }
}
fn start_battle(s: &mut Value) {
    s["fight"] = json!(true);
    s["situation"] = json!("fight");
    s["resting"] = json!(false)
}
fn end_battle(s: &mut Value) {
    s["fight"] = json!(false);
    s["situation"] = json!("normal");
    s["my_turn"] = json!(false);
    s["battle"] = json!("");
    s["battle_class"] = Value::Null;
    s["turn_of"] = json!("");
    s["place_left"] = json!(0)
}
fn person_uid(v: Option<&Value>) -> Option<String> {
    let s = v.map(crate::text)?;
    if s.is_empty() {
        None
    } else {
        Some(s.strip_prefix("person-").unwrap_or(&s).to_string())
    }
}
fn cell(v: Option<&Value>) -> Option<(i32, i32)> {
    let v = v?;
    for a in [v.get("coords"), Some(v)] {
        if let Some(a) = a
            && let Some(x) = crate::cell(a)
        {
            return Some(x);
        }
    }
    None
}
fn number(v: &Value) -> f64 {
    v.as_f64()
        .or_else(|| v.as_str()?.parse().ok())
        .unwrap_or(0.0)
}
fn result_is(d: &Value, k: &str, vals: &[i64]) -> bool {
    d.get(k).is_none() || vals.contains(&crate::num(&d[k]))
}
fn set_if(s: &mut Value, k: &str, v: Option<&Value>) {
    if let Some(v) = v.filter(|v| !v.is_null()) {
        s[k] = v.clone()
    }
}
fn inc(s: &mut Value, k: &str) {
    s[k] = json!(crate::num(&s[k]) + 1)
}
fn merge(dst: &mut Value, src: &Value) {
    if !dst.is_object() {
        *dst = json!({})
    }
    if let (Some(a), Some(b)) = (dst.as_object_mut(), src.as_object()) {
        for (k, v) in b {
            a.insert(k.clone(), v.clone());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn full_room_then_partial_objects_preserves_static_and_updates_dynamic() {
        let mut s = initial();
        absorb(
            &mut s,
            &json!({"type":"GETROOM","room":{"room_id":7,"mode":"normal","objects":[{"id":"exit1","static":1},{"id":"mob1","obj_class":"mob","coords":{"x":1,"y":2}}]}}),
        );
        absorb(
            &mut s,
            &json!({"type":"GETROOMOBJECTS","room":{"room_id":7,"objects":[{"id":"mob2","obj_class":"mob","coords":{"x":2,"y":3}}]}}),
        );
        assert!(s["objects"].get("exit1").is_some());
        assert!(s["objects"].get("mob1").is_none());
        assert!(s["objects"].get("mob2").is_some());
    }
    #[test]
    fn battle_and_health_stats_are_absorbed() {
        let mut s = initial();
        absorb(
            &mut s,
            &json!({"type":"STATSSET","stats":{"hp":12,"max_hp":20}}),
        );
        absorb(
            &mut s,
            &json!({"type":"GETBATTLEINFO","status":"placement","place_timeout":15,"battle_id":"b"}),
        );
        assert_eq!(s["stats"]["hp"], 12);
        assert_eq!(s["situation"], "placement");
        assert_eq!(s["battle"], "b");
    }
}
