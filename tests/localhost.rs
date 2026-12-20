use magic_bots::{client::Client, state, travel};
use serde_json::json;

fn local_client() -> anyhow::Result<Client> {
    let password = std::env::var("MAGIC_TEST_PLAYER_PASSWORD")?;
    let port = std::env::var("MAGIC_TEST_PORT")?.parse()?;
    Client::connect("127.0.0.1", port, "player", &password, 0)
}

#[test]
#[ignore = "requires a disposable local player with a character at (15,18) in room 700"]
fn walk_and_confirm_position() -> anyhow::Result<()> {
    let mut client = local_client()?;
    let start = state::my_cell(&client.state).expect("starting cell");
    let cells = travel::free_cells_near(&client, 1, 1);
    let next = cells.into_iter().next().expect("unoccupied neighbour");
    assert!(travel::walk_to(&mut client, next, false)?);
    let pos = client.request("CHARPOSITION", json!({}))?;
    assert_eq!(magic_bots::cell(&pos["coords"]), Some(next));
    assert_ne!(start, next);
    println!("confirmed movement {start:?} -> {next:?}");
    client.close();
    Ok(())
}

#[test]
#[ignore = "requires a disposable novice warrior at (18,18) in tutorial room 701"]
fn play_tutorial_battle() -> anyhow::Result<()> {
    use std::time::{Duration, Instant};
    let mut client = local_client()?;
    assert_eq!(magic_bots::num(&client.state["room"]["room_id"]), 701);
    assert!(client.state["objects"].get("incubator-49391").is_some());
    let mut brain = magic_bots::combat::Brain::default();
    let options = magic_bots::settings::activity_options(&json!({}));
    let human = magic_bots::human::defaults();
    client.drain_events();
    client.send(
        "INTERACT",
        json!({"id":"incubator-49391","action":"challenge"}),
    )?;
    let until = Instant::now() + Duration::from_secs(60);
    let mut turns = 0;
    let mut attacks = 0;
    while Instant::now() < until {
        client.pump(Duration::from_millis(250))?;
        let events = client.drain_events();
        for p in &events {
            if p["type"] == "CHARROUND" {
                turns += 1;
            }
            if p["type"] == "CHARABILITY" && magic_bots::num(&p["result"]) == 190 {
                attacks += 1;
            }
            if p["type"] == "ENDFIGHT" {
                assert!(turns > 0 && attacks > 0);
                let room = client.request("GETROOM", json!({}))?;
                assert_eq!(room["room"]["mode"], "normal");
                assert_eq!(magic_bots::num(&room["room"]["room_id"]), 701);
                println!("turns={turns} attacks={attacks}");
                return Ok(());
            }
        }
        if client.state["fight"] == true || client.state["my_turn"] == true {
            brain.tick(&mut client, &options, &human, &events)?;
        }
    }
    anyhow::bail!("tutorial did not finish in time, turns={turns} attacks={attacks}")
}

#[test]
#[ignore = "requires a disposable level-2 warrior with money in room 1"]
fn arena_signup() -> anyhow::Result<()> {
    use magic_bots::activities::{Shared, arena::Arena};
    use std::{
        sync::Arc,
        time::{Duration, Instant},
    };
    let mut client = local_client()?;
    assert_eq!(magic_bots::num(&client.state["room"]["room_id"]), 1);
    let list = client.request("GETTOURNEYLIST", json!({}))?;
    let row = list["list"]
        .as_array()
        .unwrap()
        .iter()
        .find(|row| row["name"] == "Арена 2" && row["status"] == "ADMITTING")
        .expect("open arena");
    let id = &row["tourney_id"];
    let opts = magic_bots::settings::activity_options(&json!({"arena":{"tourney":id,"retry":0.5}}));
    let mut arena = Arena::new(
        "player".into(),
        opts["arena"].clone(),
        Arc::new(Shared::default()),
    );
    let until = Instant::now() + Duration::from_secs(8);
    while Instant::now() < until {
        client.pump(Duration::from_millis(250))?;
        let events = client.drain_events();
        arena.tick(&mut client, &events)?;
        for p in &events {
            if p["type"] == "JOINTOURNEYERROR" {
                anyhow::bail!("signup failed: {}", p["error"]);
            }
            if p["type"] == "TOURNEYSTATUS"
                && p["status"] == "ADMITTING"
                && magic_bots::text(&p["tourney_id"]) == magic_bots::text(id)
            {
                assert_eq!(arena.claim(), Some(magic_bots::text(id)));
                client.send("LEAVETOURNEY", json!({"tourney_id":id}))?;
                return Ok(());
            }
        }
    }
    anyhow::bail!("no arena acknowledgement, claim={:?}", arena.claim())
}

#[test]
#[ignore = "requires a disposable solo level-4 warrior by the cave NPC in room 25"]
fn enter_starter_dungeon() -> anyhow::Result<()> {
    use magic_bots::activities::{Shared, dungeon::Dungeon};
    let mut c = local_client()?;
    assert_eq!(magic_bots::num(&c.state["room"]["room_id"]), 25);
    let opts = magic_bots::settings::activity_options(&json!({"dungeon":{}}));
    let mut dungeon = Dungeon::new(
        "player".into(),
        opts,
        std::sync::Arc::new(Shared::default()),
    );
    let status = dungeon.tick(&mut c, &magic_bots::human::defaults(), &[])?;
    assert_eq!(magic_bots::num(&c.state["room"]["room_id"]), 88, "{status}");
    assert_eq!(magic_bots::num(&c.state["room"]["instance"]), 1);
    Ok(())
}
