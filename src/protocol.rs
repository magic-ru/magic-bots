use anyhow::{anyhow, bail};
use serde_json::{Map, Value};
use std::collections::BTreeSet;
mod validation;

const CATALOG: &str = include_str!("protocol.json");
pub type Result<T> = anyhow::Result<T>;

fn catalog() -> &'static Value {
    static DATA: std::sync::OnceLock<Value> = std::sync::OnceLock::new();
    DATA.get_or_init(|| {
        serde_json::from_str(CATALOG).expect("src/protocol.json must be valid JSON")
    })
}

#[derive(Clone, Debug)]
pub struct Contract {
    pub command: String,
    pub required: Vec<String>,
    pub optional: Vec<String>,
    pub one_of: Vec<String>,
    pub replies: Vec<String>,
    pub untagged: Vec<String>,
    pub read_only: bool,
    pub raw_data: String,
    pub raw_limit: Option<usize>,
}

impl Contract {
    fn from_value(v: &Value) -> Result<Self> {
        fn strings(v: &Value, key: &str) -> Result<Vec<String>> {
            v.get(key)
                .and_then(Value::as_array)
                .ok_or_else(|| anyhow!("bad protocol field {key}"))?
                .iter()
                .map(|x| {
                    x.as_str()
                        .map(str::to_owned)
                        .ok_or_else(|| anyhow!("bad {key} entry"))
                })
                .collect()
        }
        Ok(Self {
            command: v["command"]
                .as_str()
                .ok_or_else(|| anyhow!("missing command"))?
                .to_owned(),
            required: strings(v, "required")?,
            optional: strings(v, "optional")?,
            one_of: strings(v, "one_of")?,
            replies: strings(v, "replies")?,
            untagged: strings(v, "untagged")?,
            read_only: v["read_only"].as_bool().unwrap_or(false),
            raw_data: v["raw_data"].as_str().unwrap_or("none").to_owned(),
            raw_limit: v["raw_limit"].as_u64().map(|n| n as usize),
        })
    }

    /// Validate a JSON object and optional binary attachment, returning the accepted fields.
    pub fn payload(
        &self,
        fields: Option<&Value>,
        raw_data: Option<&[u8]>,
    ) -> Result<Map<String, Value>> {
        let fields = match fields {
            None | Some(Value::Null) => Map::new(),
            Some(Value::Object(fields)) => fields.clone(),
            Some(_) => bail!("command parameters must be an object"),
        };
        if fields
            .keys()
            .any(|key| key == "type" || key == "tag" || key == "raw_data" || key.starts_with('_'))
        {
            bail!("reserved field in command parameters");
        }
        for key in &self.required {
            if fields.get(key).is_none_or(Value::is_null) {
                bail!("missing parameter: {key}");
            }
        }
        let allowed: BTreeSet<_> = self
            .required
            .iter()
            .chain(&self.optional)
            .map(String::as_str)
            .collect();
        let unknown: Vec<_> = fields
            .keys()
            .filter(|key| !allowed.contains(key.as_str()))
            .cloned()
            .collect();
        if !unknown.is_empty() {
            bail!("unknown parameters: {}", unknown.join(", "));
        }
        if !self.one_of.is_empty()
            && !self
                .one_of
                .iter()
                .any(|k| fields.get(k).is_some_and(|v| !v.is_null()))
        {
            bail!(
                "one of these parameters is required: {}",
                self.one_of.join(", ")
            );
        }
        if self.raw_data == "required" && raw_data.is_none() {
            bail!("binary attachment is required");
        }
        if let Some(data) = raw_data {
            if self.raw_data == "none" {
                bail!("binary attachment is not allowed");
            }
            if self.raw_limit.is_some_and(|limit| data.len() > limit) {
                bail!("binary attachment is too large");
            }
        }
        validation::check(&self.command, &fields)?;
        Ok(fields)
    }
}

pub fn command(name: &str) -> Result<Contract> {
    let doc = catalog();
    let details = doc["details"]
        .get(name)
        .ok_or_else(|| anyhow!("unknown command: {name}"))?;
    Contract::from_value(details)
}

pub fn commands() -> Result<Vec<Contract>> {
    catalog()["details"]
        .as_object()
        .ok_or_else(|| anyhow!("missing protocol details"))?
        .values()
        .map(Contract::from_value)
        .collect()
}

pub fn events() -> Result<BTreeSet<String>> {
    catalog()["index"]["events"]
        .as_array()
        .ok_or_else(|| anyhow!("missing event index"))?
        .iter()
        .map(|v| {
            v.as_str()
                .map(str::to_owned)
                .ok_or_else(|| anyhow!("bad event entry"))
        })
        .collect()
}

pub fn command_groups() -> Result<BTreeSet<String>> {
    let groups = catalog()["index"]["commands"]
        .as_object()
        .ok_or_else(|| anyhow!("missing command index"))?;
    Ok(groups
        .values()
        .filter_map(Value::as_array)
        .flatten()
        .filter_map(Value::as_str)
        .map(str::to_owned)
        .collect())
}
