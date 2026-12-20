use magic_bots::fleet::Fleet;
use serde_json::{Value, json};
use std::{fs, net::TcpListener, thread, time::Duration};

fn fixture(config: Value, accounts: &str) -> (tempfile::TempDir, Fleet, Value) {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("accounts.txt");
    fs::write(&path, accounts).unwrap();
    let mut config = config;
    config["accounts"] = json!(path);
    (dir, Fleet::new(), config)
}

fn config(port: u16, pause: f64, squads: Value) -> Value {
    json!({
        "game": {"host":"127.0.0.1", "port":port},
        "start_pause":pause,
        "humanize":{"on":false},
        "squads":squads
    })
}

#[test]
fn fleet_stop_interrupts_local_connection_retries_and_blocks_manual_restart() {
    let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
    let port = listener.local_addr().unwrap().port();
    drop(listener); // connection failures are confined to localhost
    let (_dir, fleet, cfg) = fixture(
        config(port, 0.0, json!([{"name":"one","count":1}])),
        "sample:pw\n",
    );

    fleet.start(&cfg).unwrap();
    thread::sleep(Duration::from_millis(30));
    fleet.stop();

    assert!(!fleet.running());
    assert_eq!(
        fleet.bot("sample", "start").unwrap_err().to_string(),
        "флот остановлен: нажмите «Пуск»"
    );
    assert_eq!(fleet.state()["bots"][0]["doing"], "остановлен");
}

#[test]
fn restart_replaces_the_generation_and_preserves_group_isolation() {
    let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
    let port = listener.local_addr().unwrap().port();
    drop(listener);
    let (_dir, fleet, first) = fixture(
        config(
            port,
            30.0,
            json!([
                {"name":"red","count":1}, {"name":"blue","count":1}
            ]),
        ),
        "a:pw\nb:pw\n",
    );
    fleet.start(&first).unwrap();
    let state = fleet.state();
    assert_eq!(state["bots"][0]["squad"], "red");
    assert_eq!(state["bots"][1]["squad"], "blue");
    fleet.stop();

    let second = json!({
        "accounts":first["accounts"], "game":first["game"],
        "start_pause":30.0, "humanize":{"on":false},
        "squads":[{"name":"green","count":1}]
    });
    fleet.start(&second).unwrap();
    assert_eq!(fleet.state()["bots"].as_array().unwrap().len(), 1);
    assert_eq!(fleet.state()["bots"][0]["squad"], "green");
    fleet.stop();
    assert!(!fleet.running());
}

#[test]
fn launcher_pause_is_interruptible_by_global_shutdown() {
    let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
    let port = listener.local_addr().unwrap().port();
    drop(listener);
    let (_dir, fleet, cfg) = fixture(
        config(port, 86_400.0, json!([{"name":"crew","count":2}])),
        "first:pw\nsecond:pw\n",
    );
    fleet.start(&cfg).unwrap();
    thread::sleep(Duration::from_millis(30));
    fleet.stop();
    assert!(!fleet.running());
    assert!(
        fleet.state()["bots"]
            .as_array()
            .unwrap()
            .iter()
            .all(|b| b["doing"] == "остановлен" || b["doing"] == "не в игре")
    );
}
