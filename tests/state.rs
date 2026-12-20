use magic_bots::state;
use serde_json::{Value, json};

fn packet(s: &mut Value, kind: &str, body: Value) {
    let mut p = body.as_object().cloned().unwrap_or_default();
    p.insert("type".into(), json!(kind));
    state::absorb(s, &Value::Object(p));
}

#[test]
fn arriving_object_is_remembered_with_its_coordinates() {
    let mut s = state::initial();
    packet(
        &mut s,
        "OBJARRIVE",
        json!({"id":"person-9","obj_class":"person","coords":{"x":2,"y":3}}),
    );
    assert_eq!(s["objects"]["person-9"]["coords"], json!({"x":2,"y":3}));
}

#[test]
fn partial_room_refresh_keeps_full_metadata_and_static_objects() {
    let mut s = state::initial();
    packet(
        &mut s,
        "GETROOM",
        json!({"room":{"room_id":1,"map":"2:37","name":"Площадь","objects":[
            {"id":"exit-4","obj_class":"exit","static":1}, {"id":"person-8","obj_class":"person"}
        ]}}),
    );
    packet(
        &mut s,
        "GETROOMOBJECTS",
        json!({"room":{"room_id":"1","objects":[{"id":"person-9","obj_class":"person"}]}}),
    );

    assert_eq!(s["room"]["map"], "2:37");
    assert_eq!(s["room"]["name"], "Площадь");
    assert!(s["objects"].get("exit-4").is_some());
    assert!(s["objects"].get("person-8").is_none());
    assert!(s["objects"].get("person-9").is_some());
    let ids: std::collections::BTreeSet<_> = s["room"]["objects"]
        .as_array()
        .unwrap()
        .iter()
        .map(|o| o["id"].as_str().unwrap())
        .collect();
    assert_eq!(ids, ["exit-4", "person-9"].into_iter().collect());
}

#[test]
fn partial_new_room_does_not_reuse_previous_room_data() {
    let mut s = state::initial();
    packet(
        &mut s,
        "GETROOM",
        json!({"room":{"room_id":1,"map":"2:37","objects":[{"id":"old","static":1}]}}),
    );
    packet(&mut s, "CHANGEROOM", json!({"room_id":2}));
    packet(
        &mut s,
        "GETROOMOBJECTS",
        json!({"objects":[{"id":"person-9","obj_class":"person"}]}),
    );

    assert!(s["room"].get("map").is_none());
    assert_eq!(
        s["objects"]
            .as_object()
            .unwrap()
            .keys()
            .cloned()
            .collect::<Vec<_>>(),
        vec!["person-9"]
    );
    assert_eq!(state::my_cell(&s), None);
}

#[test]
fn failed_group_leave_preserves_members_until_success() {
    let mut s = state::initial();
    packet(
        &mut s,
        "GROUPINFO",
        json!({"leader":"person-7","members":[{"id":"person-7"},{"id":"person-8"}]}),
    );
    let group = s["group"].clone();
    packet(&mut s, "LEAVEGROUP", json!({"result":2}));
    assert_eq!(s["group"], group);
    packet(&mut s, "LEAVEGROUP", json!({}));
    assert_eq!(s["group"], json!({}));
}

#[test]
fn confirmed_finish_and_rest_responses_update_state_only_on_success() {
    let mut s = state::initial();
    s["my_turn"] = json!(true);
    packet(&mut s, "TURNFINISH", json!({"result":201}));
    assert_eq!(s["my_turn"], true);
    packet(&mut s, "TURNFINISH", json!({"result":"200"}));
    assert_eq!(s["my_turn"], false);

    packet(&mut s, "CHARREST", json!({"result":341}));
    assert_eq!(s["resting"], false);
    packet(&mut s, "CHARREST", json!({"result":"340","healingrate":2}));
    assert_eq!(s["resting"], true);
    assert_eq!(s["healing"], 2.0);
}

#[test]
fn room_pending_clears_only_after_full_room_packet() {
    let mut s = state::initial();
    packet(&mut s, "CHANGEROOM", json!({"room_id":2}));
    packet(
        &mut s,
        "GETROOMOBJECTS",
        json!({"room":{"room_id":2,"objects":[]}}),
    );
    assert_eq!(s["room_pending"], true);
    packet(
        &mut s,
        "GETROOM",
        json!({"room":{"room_id":2,"map":"2:37","objects":[]}}),
    );
    assert_eq!(s["room_pending"], false);
    assert_eq!(s["room"]["map"], "2:37");
}
