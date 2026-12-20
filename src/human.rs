use rand::Rng;
use serde_json::{Value, json};
use std::time::Duration;

pub fn defaults() -> Value {
    json!({"on":true,"chat":true,"think":[150,700],"move":[80,450],"touch":[200,900],"turn":[400,1600],"hit":[250,1000],"enter":[0,2500]})
}

pub fn labels() -> Value {
    json!({"on":"вести себя по-человечески","chat":"писать в игровой чат","think":"прежде чем взяться за дело, мс","move":"после ходьбы, мс","touch":"перед тем как тронуть, мс","turn":"перед своим ходом в бою, мс","hit":"между ударами, мс","enter":"разброс перед входом в игру, мс"})
}

pub fn pause(options: &Value, kind: &str) -> Duration {
    if options.get("on").and_then(Value::as_bool) == Some(false) {
        return Duration::ZERO;
    }
    let value = options.get(kind).unwrap_or(&Value::Null);
    let number = |v: &Value| {
        v.as_f64()
            .or_else(|| v.as_str()?.parse().ok())
            .unwrap_or(0.0)
            .max(0.0)
    };
    let (a, b) = if let Some(pair) = value.as_array() {
        (
            number(pair.first().unwrap_or(&Value::Null)),
            number(pair.last().unwrap_or(&Value::Null)),
        )
    } else {
        (number(value), number(value))
    };
    let (low, high) = if a > b { (b, a) } else { (a, b) };
    if high <= 0.0 {
        return Duration::ZERO;
    }
    let ms = rand::thread_rng().gen_range(low..=high);
    Duration::from_secs_f64(ms.min(86_400_000.0) / 1000.0)
}
