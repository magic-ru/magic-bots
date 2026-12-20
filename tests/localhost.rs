use magic_bots::{client::Client, state, travel};
use serde_json::json;

#[test]
#[ignore = "requires a disposable local player with a character in a peaceful room"]
fn walk_and_confirm_position() -> anyhow::Result<()> {
    let password = std::env::var("MAGIC_TEST_PLAYER_PASSWORD")?;
    let mut client = Client::connect("127.0.0.1", 4443, "player", &password, 0)?;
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
