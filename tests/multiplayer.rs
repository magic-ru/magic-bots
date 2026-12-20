//! Run only against an isolated Classic realm with disposable test characters.
use anyhow::{Result, ensure};
use magic_bots::{
    activities::{Shared, arena::Arena, dungeon::Dungeon},
    client::Client,
    combat::Brain,
    num, settings, text,
};
use serde_json::json;
use std::{
    sync::Arc,
    time::{Duration, Instant},
};

fn connect(index: usize) -> Result<Client> {
    let port = std::env::var("MAGIC_TEST_PORT")?.parse()?;
    let password = std::env::var("MAGIC_TEST_PLAYER_PASSWORD")?;
    Client::connect(
        "127.0.0.1",
        port,
        &format!("mwb{index}@game.com"),
        &password,
        0,
    )
}

#[test]
#[ignore = "four level-2 warriors in room 1, open Арена 2 on a disposable server"]
fn tournament() -> Result<()> {
    let shared = Arc::new(Shared::default());
    let mut clients = (1..=4).map(connect).collect::<Result<Vec<_>>>()?;
    let list = clients[0].request("GETTOURNEYLIST", json!({}))?;
    let row = list["list"]
        .as_array()
        .unwrap()
        .iter()
        .find(|r| r["name"] == "Арена 2" && r["status"] == "ADMITTING")
        .expect("open arena");
    let id = &row["tourney_id"];
    let opts = settings::activity_options(&json!({"arena":{"tourney":id,"retry":0.5,"humans":0}}));
    let mut arenas: Vec<_> = (1..=4)
        .map(|i| {
            Arena::new(
                format!("mwb{i}@game.com"),
                opts["arena"].clone(),
                shared.clone(),
            )
        })
        .collect();
    let mut brains: Vec<_> = (0..4).map(|_| Brain::default()).collect();
    let mut joined = [false; 4];
    let mut started = [false; 4];
    let mut ended = [false; 4];
    let mut wins = 0;
    let mut actions = 0;
    let human = magic_bots::human::defaults();
    let until = Instant::now() + Duration::from_secs(110);
    while Instant::now() < until {
        for (i, c) in clients.iter_mut().enumerate() {
            c.pump(Duration::from_millis(25))?;
            let events = c.drain_events();
            for p in &events {
                match p["type"].as_str() {
                    Some("JOINTOURNEYERROR" | "ERROR") => {
                        anyhow::bail!("seat {i}: {:?} {}", p["type"], p["error"])
                    }
                    Some("TOURNEYSTATUS")
                        if p["status"] == "ADMITTING" && text(&p["tourney_id"]) == text(id) =>
                    {
                        joined[i] = true;
                    }
                    Some("STARTFIGHT") => {
                        started[i] = true;
                    }
                    Some("CHARABILITY") if num(&p["result"]) == 190 => {
                        actions += 1;
                    }
                    Some("ENDFIGHT") => {
                        ended[i] = true;
                        if p["state"] == "win" {
                            wins += 1;
                            assert_eq!(p["tourneystatus"], "wintourney");
                            assert_eq!(num(&p["aftermath"][0]["exp"]), 100);
                            assert_eq!(num(&p["aftermath"][0]["honour"]), 45);
                            assert_eq!(num(&p["aftermath"][0]["items"][0]["proto_id"]), 3954);
                        }
                    }
                    _ => {}
                }
                if matches!(
                    p["type"].as_str(),
                    Some(
                        "TOURNEYSTATUS"
                            | "STARTFIGHT"
                            | "ENDFIGHT"
                            | "CHARABILITY"
                            | "CHARMOVE"
                            | "TURNFINISH"
                            | "CHARROUND"
                    )
                ) {
                    println!(
                        "{i} {} {} {} {}",
                        p["type"], p["status"], p["result"], p["state"]
                    );
                }
            }
            if ended[i] {
                continue;
            }
            if c.state["fight"] == true || c.state["my_turn"] == true {
                brains[i].tick(c, &opts, &human, &events)?;
            } else if !started[i] {
                arenas[i].tick(c, &events)?;
            }
        }
        if wins == 2 && ended.iter().all(|v| *v) {
            break;
        }
    }
    ensure!(
        joined == [true; 4]
            && started == [true; 4]
            && ended == [true; 4]
            && wins == 2
            && actions > 0,
        "joined={joined:?}, started={started:?}, ended={ended:?}, wins={wins}, actions={actions}"
    );
    for client in &mut clients {
        let room = client.request("GETROOM", json!({}))?;
        assert_eq!(num(&room["room"]["room_id"]), 1);
    }
    Ok(())
}

#[test]
#[ignore = "two level-10 characters in room 73 near the Gojas entrance"]
fn group_expedition() -> Result<()> {
    let mut leader = connect(5)?;
    let mut ally = connect(6)?;
    let left = json!(format!("person-{}", text(&leader.state["uid"])));
    let right = json!(format!("person-{}", text(&ally.state["uid"])));
    let wait = Duration::from_secs(5);
    let joined = leader.request("INVITEGROUP", json!({"id":right}))?;
    assert_eq!(num(&joined["result"]), 0);
    let invitation = ally.wait("JOINCONFIRMSHOW", wait)?;
    assert_eq!(invitation["id"], left);
    let answer = ally.request("JOINCONFIRMANSWER", json!({"id":left,"answer":"yes"}))?;
    assert_eq!(num(&answer["result"]), 0);
    let opts = settings::activity_options(
        &json!({"dungeon":{"world":"gojas_dungeon","size":2,"levels":[10,10],"hp_ready":1}}),
    );
    let shared = Arc::new(Shared::default());
    let mut dungeons: Vec<_> = (5..=6)
        .map(|i| Dungeon::new(format!("mwb{i}@game.com"), opts.clone(), shared.clone()))
        .collect();
    let human = magic_bots::human::defaults();
    shared
        .ours
        .lock()
        .unwrap()
        .insert("mwb5@game.com".into(), text(&leader.state["uid"]));
    shared
        .ours
        .lock()
        .unwrap()
        .insert("mwb6@game.com".into(), text(&ally.state["uid"]));
    for (i, c) in [&mut leader, &mut ally].into_iter().enumerate() {
        c.pump(Duration::from_millis(300))?;
        let e = c.drain_events();
        let status = dungeons[i].tick(c, &human, &e)?;
        assert_eq!(
            num(&c.state["room"]["room_id"]),
            78,
            "{status} group={}",
            c.state["group"]
        );
        assert_eq!(num(&c.state["room"]["instance"]), 1);
    }
    for (c, other) in [(&mut leader, right), (&mut ally, left)] {
        c.ask_room()?;
        assert!(c.state["objects"].get(text(&other)).is_some());
    }

    let mut clients = [leader, ally];
    let mut brains = [Brain::default(), Brain::default()];
    let mut completed = [0usize; 2];
    let mut returned = [false; 2];
    let mut last = [String::new(), String::new()];
    let until = Instant::now() + Duration::from_secs(900);
    while Instant::now() < until {
        for (i, c) in clients.iter_mut().enumerate() {
            if returned[i] {
                continue;
            }
            c.pump(Duration::from_millis(100))?;
            let events = c.drain_events();
            for p in &events {
                if matches!(
                    p["type"].as_str(),
                    Some(
                        "GROUPFIGHTCONFIRMSHOW"
                            | "STARTFIGHT"
                            | "ENDFIGHT"
                            | "ERROR"
                            | "CHANGEROOM"
                            | "INTERACT"
                            | "CHARABILITY"
                            | "CHARMOVE"
                    )
                ) {
                    println!(
                        "{i} {} {} {} {} {}",
                        p["type"], p["room_id"], p["state"], p["result"], p["error"]
                    );
                }
                if p["type"] == "ENDFIGHT" {
                    assert_eq!(p["state"], "win");
                    completed[i] += 1;
                }
            }
            if c.state["fight"] == true || c.state["my_turn"] == true {
                brains[i].tick(c, &opts, &human, &events)?;
            } else if c.state["room_pending"] != true {
                if num(&c.state["room"]["room_id"]) == 73 {
                    returned[i] = true;
                    continue;
                }
                let status = dungeons[i].tick(c, &human, &events)?;
                let action = text(&status["doing"]);
                if action != last[i] {
                    println!("{i} {} {action}", c.state["room"]["room_id"]);
                    last[i] = action;
                }
            }
        }
        if returned == [true, true] {
            break;
        }
    }
    ensure!(
        completed == [6, 6] && returned == [true, true],
        "fights={completed:?} returned={returned:?}"
    );
    Ok(())
}
