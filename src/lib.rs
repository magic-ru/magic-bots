use serde_json::{Value, json};
pub type Result<T> = anyhow::Result<T>;
pub fn num(v: &Value) -> i64 {
    v.as_i64()
        .or_else(|| v.as_f64().filter(|n| n.fract() == 0.0).map(|n| n as i64))
        .or_else(|| v.as_str()?.parse().ok())
        .unwrap_or_default()
}
pub fn text(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Number(n) => n.to_string(),
        _ => String::new(),
    }
}
pub fn cell(v: &Value) -> Option<(i32, i32)> {
    let (x, y) = match v.as_array().map(Vec::as_slice) {
        Some([x, y]) => (x, y),
        None => (&v["x"], &v["y"]),
        _ => return None,
    };
    Some((text(x).parse().ok()?, text(y).parse().ok()?))
}
pub fn coords((x, y): (i32, i32)) -> Value {
    json!({"x":x,"y":y})
}
pub mod accounts;
pub mod activities;
pub mod client;
pub mod combat;
pub mod fleet;
pub mod human;
pub mod net;
pub mod protocol;
pub mod settings;
pub mod state;
pub mod tools;
pub mod travel;
pub mod web;
pub mod world;

#[test]
fn classic_stat_points_can_be_whole_floats() {
    assert_eq!(num(&json!(3.0)), 3);
    assert_eq!(num(&json!("3")), 3);
    assert_eq!(num(&json!(3.5)), 0);
}

#[test]
fn atlas_and_wire_coordinates_match() {
    assert_eq!(cell(&json!([19, 12])), Some((19, 12)));
    assert_eq!(cell(&json!({"x":19,"y":12})), Some((19, 12)));
    assert_eq!(cell(&json!([19])), None);
}
