use super::Shared;
use crate::{Result, client::Client};
use serde_json::{Value, json};
use std::{
    sync::Arc,
    time::{Duration, Instant},
};

const FORWARD: &str = "incubator-";
const WAY_OUT: &str = "instanceexit-";
const MIN_SIZE: usize = 2;
const MAX_SIZE: usize = 5;

fn level_allowed(level: i64, levels: &[Value]) -> bool {
    let low = levels.first().map(crate::num).unwrap_or_default();
    let high = levels.get(1).map(crate::num).unwrap_or_default();
    (low <= 0 || level >= low) && (high <= 0 || level <= high)
}
fn health_ready(hp: i64, max: i64, share: i64) -> bool {
    share <= 0 || max <= 0 || hp * 100 >= max * share
}

/// Stateful dungeon activity. One instance belongs to one bot; coordination is
/// shared through `Shared::party` so simultaneous bots elect a single inviter.
pub struct Dungeon {
    login: String,
    options: Value,
    enabled: bool,
    shared: Arc<Shared>,
    since: Option<Instant>,
    inside: bool,
    solo_since: Option<Instant>,
    room: Option<String>,
    ready_room: Option<String>,
    settled_room: Option<String>,
    finished: bool,
    said: Vec<String>,
    skip: Vec<String>,
    pending_invite: Option<String>,
    invite_until: Option<Instant>,
    rested_until: Option<Instant>,
    alone_since: Option<Instant>,
    hungry: bool,
    crying: bool,
}

// Classic exposes these entrances through NPC dialogue, not as clickable gates.
fn enter_dialog(
    client: &mut Client,
    npc: &str,
    dialog_id: i64,
    answer: i64,
    destination: i64,
) -> Result<bool> {
    let Some(at) = crate::cell(&client.state["objects"][npc]["coords"]) else {
        return Ok(false);
    };
    if !crate::travel::walk_to(client, at, true)? {
        return Ok(false);
    }
    client.send("INTERACT", json!({"id":npc,"action":"dialog"}))?;
    let dialog = client.wait_any(&["DIALOGSTART", "INTERACT"], Duration::from_secs(3))?;
    if crate::num(&dialog["dialog_id"]) != dialog_id
        || !dialog["answers"].as_array().is_some_and(|answers| {
            answers
                .iter()
                .any(|a| crate::num(&a["answer_id"]) == answer)
        })
    {
        return Ok(false);
    }
    client.send("DIALOGANSWER", json!({"answer_id":answer}))?;
    let entry = client.wait_any(&["CHANGEROOM", "DIALOGANSWER"], Duration::from_secs(3))?;
    if crate::num(&entry["room_id"]) != destination {
        return Ok(false);
    }
    client.wait("GETROOM", Duration::from_secs(5))?;
    Ok(crate::num(&client.state["room"]["room_id"]) == destination)
}

impl Dungeon {
    pub fn new(login: String, options: Value, shared: Arc<Shared>) -> Self {
        let enabled = options.get("dungeon").is_some();
        let options = options.get("dungeon").cloned().unwrap_or(options);
        Self {
            login,
            options,
            enabled,
            shared,
            since: None,
            inside: false,
            solo_since: None,
            room: None,
            ready_room: None,
            settled_room: None,
            finished: false,
            said: Vec::new(),
            skip: Vec::new(),
            pending_invite: None,
            invite_until: None,
            rested_until: None,
            alone_since: None,
            hungry: true,
            crying: false,
        }
    }

    pub fn reset(&mut self) {
        self.shared.party.gone(&self.login);
        self.inside = false;
        self.solo_since = None;
        self.room = None;
        self.ready_room = None;
        self.settled_room = None;
        self.finished = false;
        self.said.clear();
        self.skip.clear();
        self.pending_invite = None;
        self.invite_until = None;
        self.alone_since = None;
        self.hungry = true;
        self.crying = false;
    }

    fn want(&self) -> usize {
        crate::num(&self.options["size"]).clamp(1, MAX_SIZE as i64) as usize
    }
    fn once(&mut self, key: &str) -> bool {
        if self.said.iter().any(|s| s == key) {
            false
        } else {
            self.said.push(key.into());
            true
        }
    }
    fn world(&self) -> String {
        self.options["world"]
            .as_str()
            .unwrap_or("noob_dungeon")
            .to_owned()
    }
    fn result(&self, doing: &str) -> Value {
        json!({"doing":doing,"claim":false,"dungeon":self.inside})
    }

    fn band_key(&self, client: &Client) -> String {
        let world = self.world();
        let group_id = crate::text(&client.state["char"]["group"]["group_id"]);
        if !group_id.is_empty() && group_id != "null" {
            format!("{world}/group/{group_id}")
        } else {
            let mut ids = client.state["group"]["members"]
                .as_array()
                .cloned()
                .unwrap_or_default()
                .iter()
                .map(crate::text)
                .collect::<Vec<_>>();
            ids.sort();
            if ids.is_empty() {
                format!("{world}/solo/{}", self.login)
            } else {
                format!("{world}/members/{}", ids.join(","))
            }
        }
    }

    fn tell(&self, client: &mut Client, human: &Value, message: &str) {
        if human["chat"].as_bool().unwrap_or(false)
            && client.state["group"]["members"]
                .as_array()
                .is_some_and(|m| m.len() >= MIN_SIZE)
        {
            let _ = client.send("CHATMESSAGEGROUP", json!({"text":message}));
        }
    }

    fn party_mates(&self, client: &Client) -> (Vec<String>, Vec<String>) {
        let ours = self
            .shared
            .ours
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .values()
            .cloned()
            .collect::<Vec<_>>();
        let group = client.state["group"]["members"]
            .as_array()
            .cloned()
            .unwrap_or_default()
            .iter()
            .map(crate::text)
            .filter(|uid| uid != &crate::text(&client.state["uid"]) && ours.contains(uid))
            .collect::<Vec<_>>();
        let here = client.state["objects"]
            .as_object()
            .into_iter()
            .flat_map(|m| m.iter())
            .filter(|(_, o)| o["obj_class"] == "person")
            .map(|(id, _)| id.strip_prefix("person-").unwrap_or(id).to_owned())
            .collect::<Vec<_>>();
        let present = group
            .iter()
            .filter(|uid| here.contains(uid))
            .cloned()
            .collect();
        (present, group)
    }

    fn may_start(&self, client: &Client) -> bool {
        let order = client.state["group"]["members"]
            .as_array()
            .cloned()
            .unwrap_or_default()
            .iter()
            .map(crate::text)
            .collect::<Vec<_>>();
        if order.len() < MIN_SIZE {
            return self.want() < MIN_SIZE;
        }
        if !self.options["lead"].as_bool().unwrap_or(false) {
            return client.state["group"]["leader"] == client.state["uid"];
        }
        let ours = self
            .shared
            .ours
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .values()
            .cloned()
            .collect::<Vec<_>>();
        let here = client.state["objects"]
            .as_object()
            .into_iter()
            .flat_map(|m| m.iter())
            .filter(|(_, o)| o["obj_class"] == "person")
            .map(|(id, _)| id.strip_prefix("person-").unwrap_or(id).to_owned())
            .chain(std::iter::once(crate::text(&client.state["uid"])))
            .collect::<Vec<_>>();
        order
            .iter()
            .find(|uid| ours.contains(uid) && here.contains(uid))
            .is_none_or(|uid| uid == &crate::text(&client.state["uid"]))
    }

    fn ready_health(&self, client: &Client) -> bool {
        let share = crate::num(&self.options["hp_ready"]).max(0);
        let hp = crate::num(&client.state["stats"]["hp"]);
        let max = crate::num(&client.state["stats"]["max_hp"]);
        health_ready(hp, max, share)
    }

    fn guard(&self, client: &Client) -> Option<(String, (i32, i32))> {
        client.state["objects"]
            .as_object()?
            .iter()
            .filter(|(id, o)| {
                o["obj_class"] == "mob"
                    && !self.skip.contains(id)
                    && (o["stats"]["hp"].is_null() || crate::num(&o["stats"]["hp"]) > 0)
            })
            .find_map(|(id, o)| {
                crate::cell(&o["cell"])
                    .or_else(|| crate::cell(&o["coords"]))
                    .map(|p| (id.clone(), p))
            })
    }

    fn use_object(&self, client: &mut Client, id: &str) -> Result<bool> {
        if let Some(obj) = client.state["objects"].get(id)
            && let Some(cell) = crate::cell(&obj["cell"]).or_else(|| crate::cell(&obj["coords"]))
        {
            let _ = crate::travel::walk_to(client, cell, true)?;
        }
        crate::travel::touch(client, id)
    }

    fn eat(&mut self, client: &mut Client) -> bool {
        let name = self.options["snack"].as_str().unwrap_or("").trim();
        if name.is_empty() || !self.hungry {
            return false;
        }
        let _ = client.send("INVENTORY_USABLE", json!({}));
        let _ = client.pump(Duration::from_millis(500));
        let item = client.state["items"]
            .as_array()
            .and_then(|items| {
                items.iter().find(|i| {
                    i["name"]
                        .as_str()
                        .unwrap_or("")
                        .trim()
                        .eq_ignore_ascii_case(name)
                })
            })
            .map(|i| i["item_id"].clone());
        let Some(item) = item else {
            self.hungry = false;
            return false;
        };
        let _ = client.send("ITEMUSE", json!({"item_id":item}));
        let _ = client.pump(Duration::from_millis(500));
        self.ready_health(client)
    }

    fn mend(&mut self, client: &mut Client, human: &Value, first: i64) -> Result<Value> {
        if self.eat(client) {
            self.crying = false;
            return Ok(self.result("поел и продолжаю поход"));
        }
        if !self.crying {
            self.crying = true;
            self.ready_room = None;
            self.tell(client, human, "хилл");
        }
        let here = crate::num(&client.state["room"]["room_id"]);
        if here != first {
            let _ = crate::travel::go_to(client, first);
            return Ok(self.result("иду лечиться у входа"));
        }
        if !client.state["resting"].as_bool().unwrap_or(false) {
            let _ = client.send("CHARREST", json!({}));
        }
        let _ = client.send("GETCHARINFO", json!({"id":client.state["uid"]}));
        Ok(self.result("лечусь у входа"))
    }

    /// Performs one non-blocking scheduler step. The bot fleet owns combat ticks;
    /// this activity only handles assembling, entering, and leaving a dungeon.
    pub fn tick(
        &mut self,
        client: &mut Client,
        _human: &Value,
        _events: &[Value],
    ) -> Result<Value> {
        if !self.enabled {
            return Ok(json!({"doing":"","claim":false,"dungeon":false,"allow_combat":true}));
        }
        if self.want() > 1
            && client.state["group"]["members"]
                .as_array()
                .is_some_and(|m| m.len() > 1)
            && let Some(battle) = _events
                .iter()
                .find(|p| p["type"] == "GROUPFIGHTCONFIRMSHOW")
                .and_then(|p| p.get("battle_id"))
        {
            client.send(
                "GROUPFIGHTCONFIRMANSWER",
                json!({"battle_id":battle,"answer":"yes"}),
            )?;
            return Ok(self.result("присоединяюсь к бою группы"));
        }
        let room_id = crate::num(&client.state["room"]["room_id"]);
        let room_text = room_id.to_string();
        let atlas = crate::travel::atlas::Atlas::embedded();
        let plan = atlas.dungeon(&self.world());
        if plan.is_null() || plan.as_object().is_none_or(|o| o.is_empty()) {
            let _ = self.once("plan");
            return Ok(self.result("подземелье не отмечено на карте"));
        }
        let in_instance = crate::text(&client.state["room"]["instance"]) != "0"
            && !crate::text(&client.state["room"]["instance"]).is_empty()
            && atlas.world(room_id) == self.world();
        let members = client.state["group"]["members"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        let crowd = members.len();
        if in_instance {
            if !self.inside {
                self.inside = true;
                self.since = Some(Instant::now());
                self.shared.party.gone(&self.login);
            }
            if self.room.as_deref() != Some(&room_text) {
                self.room = Some(room_text.clone());
                self.skip.clear();
                self.ready_room = None;
            }
            if self.want() >= MIN_SIZE && crowd < MIN_SIZE {
                let since = *self.solo_since.get_or_insert_with(Instant::now);
                if since.elapsed() > Duration::from_secs(15) {
                    self.said.push("solo".into());
                    if room_id == crate::num(&plan["first"]) {
                        if let Some(exit) = client.state["objects"]
                            .as_object()
                            .and_then(|o| o.keys().find(|id| id.starts_with(WAY_OUT)))
                            .cloned()
                        {
                            let _ = self.use_object(client, &exit);
                        }
                        return Ok(self.result("выхожу из подземелья"));
                    }
                    let _ = crate::travel::go_to(client, crate::num(&plan["first"]));
                    return Ok(self.result("иду на выход"));
                }
                let _ = client.send("GETGROUPINFO", json!({}));
                return Ok(self.result("жду товарищей"));
            }
            self.solo_since = None;
            let boss_id = crate::text(&plan["boss"]["id"]);
            let band = self.band_key(client);
            let boss_dead =
                !boss_id.is_empty() && client.state["objects"][&boss_id]["obj_class"] == "exit";
            if boss_dead {
                self.shared
                    .party
                    .mark_beaten(&band, Duration::from_secs(600));
            }
            if self.finished
                || self
                    .shared
                    .party
                    .is_beaten(&band, self.since.unwrap_or_else(Instant::now))
            {
                self.finished = true;
                self.tell(client, _human, "спасибо");
                if let Some(exit) = client.state["objects"]
                    .as_object()
                    .and_then(|o| {
                        o.keys()
                            .find(|id| id.starts_with(WAY_OUT) || id.as_str() == boss_id)
                    })
                    .cloned()
                {
                    let _ = self.use_object(client, &exit);
                } else {
                    let _ = crate::travel::go_to(client, crate::num(&plan["first"]));
                }
                return Ok(self.result("выхожу из подземелья"));
            }
            let limit = crate::num(&self.options["minutes"]).max(0) as u64;
            if limit > 0
                && self
                    .since
                    .is_some_and(|t| t.elapsed() > Duration::from_secs(limit * 60))
            {
                if room_id == crate::num(&plan["first"]) {
                    if let Some(exit) = client.state["objects"]
                        .as_object()
                        .and_then(|o| o.keys().find(|id| id.starts_with(WAY_OUT)))
                        .cloned()
                    {
                        let _ = self.use_object(client, &exit);
                    }
                } else {
                    let _ = crate::travel::go_to(client, crate::num(&plan["first"]));
                }
                return Ok(self.result("иду на выход"));
            }
            if !self.ready_health(client) {
                if crate::num(&client.state["stats"]["hp"]) <= 0 {
                    let _ = client.send("GETCHARINFO", json!({"id":client.state["uid"]}));
                    return Ok(self.result("жду возвращения после гибели"));
                }
                return self.mend(client, _human, crate::num(&plan["first"]));
            }
            self.crying = false;
            if client.state["resting"].as_bool().unwrap_or(false) {
                let _ = client.send("CHARSTAND", json!({}));
            }
            let guard = self.guard(client);
            if let Some((id, cell)) = guard {
                if self.ready_room.as_deref() != Some(&room_text) {
                    self.ready_room = Some(room_text.clone());
                    self.tell(client, _human, "+");
                }
                let at_boss = crate::text(&plan["boss"]["room"]) == room_text;
                if at_boss && !self.options["boss"].as_bool().unwrap_or(true) {
                    return Ok(self.result("жду своих у босса"));
                }
                if !self.may_start(client) {
                    let _ = crate::travel::step_aside(client);
                    return Ok(self.result("жду, когда начнут"));
                }
                let (here, group) = self.party_mates(client);
                if !group.is_empty() && here.len() < group.len() {
                    let since = *self.alone_since.get_or_insert_with(Instant::now);
                    if since.elapsed()
                        < Duration::from_secs(crate::num(&self.options["wait_mates"]).max(0) as u64)
                    {
                        let _ = crate::travel::step_aside(client);
                        return Ok(self.result("жду товарищей"));
                    }
                } else {
                    self.alone_since = None;
                }
                if !crate::travel::attack(client, &id, cell)? {
                    self.skip.push(id);
                }
                return Ok(self.result("атакую стража"));
            }
            if let Some(exit) = client.state["objects"]
                .as_object()
                .and_then(|o| o.keys().find(|id| id.starts_with(FORWARD)))
                .cloned()
            {
                let _ = self.use_object(client, &exit);
                self.hungry = true;
                return Ok(self.result("иду вглубь подземелья"));
            }
            return Ok(self.result("в подземелье"));
        }
        if self.inside {
            let _ = client.send("LEAVEGROUP", json!({}));
            self.reset();
            self.since = None;
            let again = crate::num(&self.options["again"]).max(0) as u64;
            if again > 0 {
                self.rested_until = Some(Instant::now() + Duration::from_secs(again));
            }
            return Ok(self.result("вышел из подземелья"));
        }
        if self
            .rested_until
            .is_some_and(|until| Instant::now() < until)
        {
            return Ok(self.result("отдыхаю после похода"));
        }
        let from = crate::num(&plan["from"]);
        if room_id != from {
            self.shared.party.gone(&self.login);
            let _ = crate::travel::go_to(client, from);
            return Ok(self.result("иду к входу в подземелье"));
        }
        let level = crate::num(&client.state["stats"]["level"]);
        let levels = self.options["levels"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        if !level_allowed(level, &levels) {
            self.shared.party.gone(&self.login);
            return Ok(self.result("не подхожу по уровню"));
        }
        if self.world() == "noob_dungeon" && (self.want() != 1 || crowd > 1) {
            self.shared.party.gone(&self.login);
            return Ok(self.result("в пещеру можно войти только одному"));
        }
        if self.want() > 1 && crowd == 0 {
            let uid = crate::text(&client.state["invited"]["uid"]);
            if !uid.is_empty() && uid != crate::text(&client.state["uid"]) {
                let _ = client.send(
                    "JOINCONFIRMANSWER",
                    json!({"id":format!("person-{uid}"),"answer":"yes"}),
                );
                let _ = client.send("GETGROUPINFO", json!({}));
                return Ok(self.result("принимаю приглашение в группу"));
            }
        }
        if self.want() == 1 || crowd >= self.want() {
            self.shared.party.gone(&self.login);
            let entered = if self.world() == "noob_dungeon"
                && from == 25
                && client.state["objects"].get("npc-54").is_some()
            {
                enter_dialog(client, "npc-54", 50, 44, 88)?
            } else if self.world() == "gojas_dungeon"
                && from == 73
                && client.state["objects"].get("npc-21487").is_some()
            {
                enter_dialog(client, "npc-21487", 627, 1312, 78)?
            } else if let Some(gate) = atlas.gate(from, Some(&self.world())) {
                let Some(at) = crate::cell(&gate["at"]) else {
                    return Ok(self.result("нет координат входа"));
                };
                crate::travel::walk_to(client, at, true)?
                    && crate::travel::touch(client, &crate::text(&gate["id"]))?
            } else {
                false
            };
            if !entered {
                return Ok(self.result("вход в подземелье недоступен"));
            }
            self.since = Some(Instant::now());
            return Ok(self.result("вхожу в подземелье"));
        }
        let free = crowd == 0 || client.state["group"]["leader"] == client.state["uid"];
        self.shared.party.wait(
            &self.login,
            &crate::text(&client.state["uid"]),
            &self.world(),
            free,
        );
        if self.options["invite"].as_bool().unwrap_or(true)
            && free
            && self.shared.party.calling(&self.login)
        {
            if self
                .pending_invite
                .as_ref()
                .is_some_and(|uid| members.iter().any(|m| crate::text(m) == *uid))
            {
                self.pending_invite = None;
                self.invite_until = None;
            }
            if self.pending_invite.is_some()
                && self.invite_until.is_some_and(|t| Instant::now() < t)
            {
                return Ok(self.result("жду ответа на приглашение"));
            }
            let mates = self.shared.party.mates(&self.login);
            if let Some((_, uid)) = mates
                .iter()
                .find(|(_, uid)| self.pending_invite.as_ref() != Some(uid))
                .or_else(|| mates.first())
            {
                self.pending_invite = Some(uid.clone());
                self.invite_until = Some(Instant::now() + Duration::from_secs(15));
                let _ = client.send("INVITEGROUP", json!({"id":format!("person-{uid}")}));
                return Ok(self.result("собираю группу"));
            }
        }
        Ok(self.result("жду попутчиков"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn group_size_is_clamped() {
        let shared = Arc::new(Shared::default());
        let d = Dungeon::new("x".into(), json!({"size":99}), shared);
        assert_eq!(d.want(), MAX_SIZE);
    }
    #[test]
    fn default_world_is_noob_dungeon() {
        let shared = Arc::new(Shared::default());
        let d = Dungeon::new("x".into(), json!({}), shared);
        assert_eq!(d.world(), "noob_dungeon");
    }
    #[test]
    fn level_range_and_health_threshold_match_dungeon_settings() {
        assert!(level_allowed(4, &[json!(4), json!(8)]));
        assert!(level_allowed(8, &[json!(4), json!(8)]));
        assert!(!level_allowed(3, &[json!(4), json!(8)]));
        assert!(!level_allowed(9, &[json!(4), json!(8)]));
        assert!(health_ready(80, 100, 80));
        assert!(!health_ready(79, 100, 80));
        assert!(health_ready(1, 100, 0));
    }
    #[test]
    fn missing_dungeon_key_disables_actions() {
        let d = Dungeon::new(
            "x".into(),
            json!({"wander":{}}),
            Arc::new(Shared::default()),
        );
        assert!(!d.enabled);
    }
    #[test]
    fn bots_at_same_dungeon_elect_one_inviter_and_share_boss_finish() {
        let shared = Shared::default();
        shared.party.wait("a", "11", "noob_dungeon", true);
        shared.party.wait("b", "22", "noob_dungeon", true);
        assert!(shared.party.calling("a"));
        assert!(!shared.party.calling("b"));
        assert_eq!(shared.party.mates("a"), vec![("b".into(), "22".into())]);
        let raid_started = Instant::now();
        shared
            .party
            .mark_beaten("noob_dungeon/group/7", Duration::from_secs(600));
        assert!(shared.party.is_beaten("noob_dungeon/group/7", raid_started));
        assert!(!shared.party.is_beaten("noob_dungeon/group/8", raid_started));
    }
}
