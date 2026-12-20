use magic_bots::protocol::{command, command_groups, commands, events};
use serde_json::{Value, json};
use std::collections::BTreeSet;

#[test]
fn catalog_commands_and_groups_cover_the_same_contracts() {
    let specs = commands().unwrap();
    let names: BTreeSet<_> = specs.iter().map(|s| s.command.clone()).collect();
    assert_eq!(names.len(), specs.len(), "duplicate command contracts");
    assert_eq!(names, command_groups().unwrap());
    for spec in specs {
        assert_eq!(command(&spec.command).unwrap().command, spec.command);
    }
}

#[test]
fn every_command_has_valid_reply_and_untagged_references() {
    let event_set = events().unwrap();
    for spec in commands().unwrap() {
        assert!(
            spec.replies.iter().all(|reply| event_set.contains(reply)),
            "{} has unknown reply",
            spec.command
        );
        assert!(
            spec.untagged
                .iter()
                .all(|reply| spec.replies.contains(reply)),
            "{} has untagged non-reply",
            spec.command
        );
    }
}

#[test]
fn every_catalog_command_accepts_a_complete_minimal_payload() {
    for spec in commands().unwrap() {
        let fields: serde_json::Map<String, Value> = spec
            .required
            .iter()
            .map(|k| (k.clone(), valid_value(&spec.command, k)))
            .collect();
        let mut fields = fields;
        if !spec.one_of.is_empty() {
            fields.insert(spec.one_of[0].clone(), json!("fixture"));
        }
        if spec.command == "LOGIN" {
            fields.insert("login".into(), json!("user"));
            fields.insert("auth".into(), json!("secret"));
        }
        if spec.command == "POSTBOX_PROCESS" {
            fields.insert("cmd".into(), json!("send"));
            fields.insert("login".into(), json!("user"));
            fields.insert("header".into(), json!("subject"));
            fields.insert("body".into(), json!("message"));
        }
        let raw = (spec.raw_data != "none").then_some(&b"attachment"[..]);
        assert!(
            spec.payload(Some(&Value::Object(fields)), raw).is_ok(),
            "{} rejected valid payload",
            spec.command
        );
    }
}

fn valid_value(command: &str, key: &str) -> Value {
    match (command, key) {
        ("LOGIN", "login") => json!("user"),
        ("LOGIN", "auth") => json!("secret"),
        ("POSTBOX_PROCESS", "cmd") => json!("send"),
        ("POSTBOX_PROCESS", "item_id") => json!(1),
        ("POSTBOX_PROCESS", "body") => json!("text"),
        (
            "CHATMESSAGE" | "CHATMESSAGEREGULAR" | "CHATMESSAGEPRIVATE" | "CHATMESSAGEGROUP"
            | "CHATMESSAGECLAN" | "CHATMESSAGETRADE" | "ITEMCHATMESSAGE",
            "text",
        ) => json!("hello"),
        ("CHATMESSAGEPRIVATE", "target") => json!("player"),
        ("EXCHANGECONFIRMANSWER", "answer") => json!("yes"),
        ("WAREHOUSE_PROCESS", "cmd") => json!("put"),
        ("AUCTION_BID", "bid") => json!(1),
        ("EXCHANGEMONEY", _) => json!(0),
        (
            "AUCTION_ADD" | "WAREHOUSE_PROCESS" | "ADDBUYITEM" | "ADDSELLITEM" | "EXCHANGEADDITEM"
            | "CREDIT",
            _,
        ) => json!(1),
        (_, "item_id" | "item_num" | "buyout" | "count" | "loan") => json!(1),
        _ => json!("fixture"),
    }
}

#[test]
fn validates_required_optional_reserved_and_one_of_fields() {
    let login = command("LOGIN").unwrap();
    assert!(login.payload(Some(&json!({"login":"u"})), None).is_err());
    assert!(
        login
            .payload(Some(&json!({"login":"u","auth":"x","extra":1})), None)
            .is_err()
    );
    assert!(
        login
            .payload(Some(&json!({"login":"u","auth":"x","tag":"1"})), None)
            .is_err()
    );
    assert!(
        login
            .payload(Some(&json!({"login":"u","auth":"x","_uid":1})), None)
            .is_err()
    );
    assert!(login.payload(Some(&json!([])), None).is_err());
    assert!(
        login
            .payload(Some(&json!({"login":"u","auth":"x"})), None)
            .is_ok()
    );

    let foe = command("ADDFOE").unwrap();
    assert!(foe.payload(Some(&json!({})), None).is_err());
    assert!(foe.payload(Some(&json!({"name":"fixture"})), None).is_ok());
    assert!(
        foe.payload(Some(&json!({"id":"","name":null})), None)
            .is_ok()
    );
}

#[test]
fn validates_binary_attachment_policy_and_limits() {
    let no_attachment = command("GETROOM").unwrap();
    assert!(no_attachment.payload(None, Some(b"data")).is_err());
    let raw_specs: Vec<_> = commands()
        .unwrap()
        .into_iter()
        .filter(|s| s.raw_data != "none")
        .collect();
    assert!(!raw_specs.is_empty());
    for spec in raw_specs {
        if spec.raw_data == "required" {
            assert!(
                spec.payload(None, None).is_err(),
                "{} accepted missing attachment",
                spec.command
            );
        }
        if let Some(limit) = spec.raw_limit {
            assert!(spec.payload(None, Some(&vec![0; limit])).is_ok());
            assert!(spec.payload(None, Some(&vec![0; limit + 1])).is_err());
        }
    }
}

#[test]
fn rejects_invalid_domain_values_for_commands_with_checks() {
    let bad = [
        ("LOGIN", json!({"login":"u","auth":"","tk":""})),
        ("CHATMESSAGE", json!({"text":"  "})),
        ("CHATMESSAGE", json!({"text":"/help"})),
        (
            "CHATMESSAGEREGULAR",
            json!({"text":"hello","channel":"trade"}),
        ),
        ("CHATMESSAGEPRIVATE", json!({"text":"hello"})),
        ("POSTBOX_PROCESS", json!({"cmd":"drop","item_id":1})),
        (
            "POSTBOX_PROCESS",
            json!({"cmd":"send","login":"x","header":"h","body":"b","item_id":1}),
        ),
        ("POSTBOX_PROCESS", json!({"cmd":"take","item_id":[1,0]})),
        ("ADDBUYITEM", json!({"item_id":2,"count":0})),
        ("ADDBUYITEM", json!({"item_id":2,"reason":"no_money"})),
        ("CREDIT", json!({"repay":2})),
        ("CREDIT", json!({"loan":0})),
        ("WAREHOUSE_PROCESS", json!({"cmd":"delete","item_id":1})),
        ("EXCHANGECONFIRMANSWER", json!({"answer":"maybe"})),
        ("EXCHANGEMONEY", json!({"money":-1})),
        ("AUCTION_ADD", json!({"buyout":1,"item_id":1,"item_num":0})),
        ("AUCTION_BID", json!({"auction_id":1,"bid":3})),
    ];
    for (name, payload) in bad {
        assert!(
            command(name)
                .unwrap()
                .payload(Some(&payload), None)
                .is_err(),
            "{name} accepted {payload}"
        );
    }
}

#[test]
fn unknown_commands_and_events_are_not_silently_accepted() {
    assert!(command("NOT_A_COMMAND").is_err());
    assert!(!events().unwrap().contains("NOT_AN_EVENT"));
}
