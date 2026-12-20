use serde_json::{Value, json};
pub type Result<T> = anyhow::Result<T>;
pub fn num(v: &Value) -> i64 {
    v.as_i64()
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
    Some((text(&v["x"]).parse().ok()?, text(&v["y"]).parse().ok()?))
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
pub mod settings;
pub mod state;
pub mod tools;
pub mod travel;
pub mod web;
pub mod world;
