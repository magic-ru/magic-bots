use anyhow::{Result, bail};
use serde_json::{Map, Value};

fn str_nonempty(v: Option<&Value>, trimmed: bool) -> bool {
    v.and_then(Value::as_str).is_some_and(|s| {
        if trimmed {
            !s.trim().is_empty()
        } else {
            !s.is_empty()
        }
    })
}
fn integer(name: &str, value: &Value, allow_zero: bool) -> Result<()> {
    let digits = match value {
        Value::String(s) => s.clone(),
        Value::Number(n) => n.to_string(),
        _ => String::new(),
    };
    let valid = !digits.is_empty()
        && digits.bytes().all(|b| b.is_ascii_digit())
        && (allow_zero || digits.bytes().any(|b| b != b'0'));
    if !valid {
        bail!(
            "{name} must be an ASCII integer {}",
            if allow_zero {
                "at least zero"
            } else {
                "greater than zero"
            }
        );
    }
    Ok(())
}
fn count(body: &Map<String, Value>) -> Result<()> {
    if let Some(v) = body.get("count") {
        integer("count", v, false)?;
    }
    Ok(())
}
fn chat(body: &Map<String, Value>, expected: Option<&str>) -> Result<()> {
    let message = body.get("text").and_then(Value::as_str).unwrap_or("");
    if message.trim().is_empty() {
        bail!("message text is required");
    }
    let trimmed = message.trim_start();
    let first = trimmed.strip_prefix('/').unwrap_or("");
    let command = first
        .chars()
        .take_while(|c| c.is_alphanumeric() || *c == '_')
        .count();
    if command > 0 {
        bail!("chat text must not be a command");
    }
    let channel = body.get("channel").and_then(Value::as_str);
    if body.contains_key("channel")
        && !body["channel"].is_null()
        && !["regular", "private", "group", "clan", "trade"].contains(&channel.unwrap_or(""))
    {
        bail!("unknown chat channel");
    }
    if expected.is_some_and(|e| channel.is_some_and(|c| c != e)) {
        bail!("chat channel does not match message type");
    }
    if channel == Some("private") && !str_nonempty(body.get("target"), false) {
        bail!("private message target is required");
    }
    Ok(())
}
fn letter_id(v: Option<&Value>) -> bool {
    match v {
        Some(Value::Number(n)) => n.as_u64().is_some_and(|n| n > 0),
        Some(Value::String(s)) => {
            !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()) && s.bytes().any(|b| b != b'0')
        }
        _ => false,
    }
}
fn postbox(body: &Map<String, Value>) -> Result<()> {
    let operation = body.get("cmd").and_then(Value::as_str).unwrap_or("");
    match operation {
        "send" => {
            if !str_nonempty(body.get("login"), true)
                || !body.get("header").is_some_and(Value::is_string)
                || !body.get("body").is_some_and(Value::is_string)
            {
                bail!("mail requires recipient, subject, and body");
            }
            if body.contains_key("item_id") {
                bail!("item_id is only for received mail");
            }
        }
        "open" | "take" | "delete" => {
            let valid = if operation != "open" {
                body.get("item_id").and_then(Value::as_array).map_or_else(
                    || letter_id(body.get("item_id")),
                    |ids| !ids.is_empty() && ids.iter().all(|id| letter_id(Some(id))),
                )
            } else {
                letter_id(body.get("item_id"))
            };
            if !valid {
                bail!("mail operation requires a valid item_id");
            }
            if body
                .keys()
                .any(|k| !["cmd", "item_id"].contains(&k.as_str()))
            {
                bail!("send fields cannot be used with received mail");
            }
        }
        _ => bail!("unknown mailbox operation"),
    }
    Ok(())
}

pub(super) fn check(command: &str, body: &Map<String, Value>) -> Result<()> {
    match command {
        "LOGIN" => {
            let credentials =
                str_nonempty(body.get("login"), false) && str_nonempty(body.get("auth"), false);
            if !(credentials
                || str_nonempty(body.get("rsid"), false)
                || str_nonempty(body.get("tk"), false))
            {
                bail!("login and auth, session, or token are required");
            }
        }
        "CHATMESSAGE" | "ITEMCHATMESSAGE" => chat(body, None)?,
        "CHATMESSAGEREGULAR" => chat(body, Some("regular"))?,
        "CHATMESSAGEPRIVATE" => chat(body, Some("private"))?,
        "CHATMESSAGEGROUP" => chat(body, Some("group"))?,
        "CHATMESSAGECLAN" => chat(body, Some("clan"))?,
        "CHATMESSAGETRADE" => chat(body, Some("trade"))?,
        "POSTBOX_PROCESS" => postbox(body)?,
        "ADDBUYITEM" => {
            count(body)?;
            if body.contains_key("reason")
                && (body["reason"] != "no_money"
                    || body
                        .get("item_id")
                        .map(Value::to_string)
                        .unwrap_or_default()
                        .trim_matches('"')
                        != "4")
            {
                bail!("reason=no_money is only valid for currency exchange");
            }
        }
        "ADDSELLITEM" | "EXCHANGEADDITEM" => count(body)?,
        "CREDIT" => {
            if let Some(repay) = body.get("repay")
                && (body.contains_key("loan") || repay.to_string().trim_matches('"') != "1")
            {
                bail!("repayment requires repay=1 alone");
            }
            if let Some(loan) = body.get("loan") {
                integer("loan", loan, false)?;
            }
        }
        "WAREHOUSE_PROCESS" => {
            if !["put", "get"].contains(&body.get("cmd").and_then(Value::as_str).unwrap_or("")) {
                bail!("cmd must be put or get");
            }
            integer("item_id", &body["item_id"], false)?;
            count(body)?;
        }
        "EXCHANGECONFIRMANSWER" => {
            if !["yes", "no", "busy"]
                .contains(&body.get("answer").and_then(Value::as_str).unwrap_or(""))
            {
                bail!("answer must be yes, no, or busy");
            }
        }
        "EXCHANGEMONEY" => integer("money", &body["money"], true)?,
        "AUCTION_ADD" => {
            integer("buyout", &body["buyout"], false)?;
            integer("item_num", &body["item_num"], false)?;
        }
        "AUCTION_BID"
            if !["1", "2"].contains(
                &body
                    .get("bid")
                    .map(Value::to_string)
                    .unwrap_or_default()
                    .trim_matches('"'),
            ) =>
        {
            bail!("bid must be 1 (bid) or 2 (buyout)");
        }
        _ => {}
    }
    Ok(())
}
