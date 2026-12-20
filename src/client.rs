use crate::{Result, net::Connection};
use serde_json::{Value, json};
use std::{
    collections::VecDeque,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    time::{Duration, Instant},
};

const HOPELESS: &[&str] = &["AuthenticationFailed", "LoginFailed", "NoChars"];
#[derive(Debug)]
pub struct Rejected {
    pub kind: String,
    pub text: String,
}
impl std::fmt::Display for Rejected {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "{}",
            if self.text.is_empty() {
                &self.kind
            } else {
                &self.text
            }
        )
    }
}
impl std::error::Error for Rejected {}
impl Rejected {
    pub fn hopeless(&self) -> bool {
        HOPELESS.contains(&self.kind.as_str())
    }
}

pub struct Client {
    pub state: Value,
    conn: Option<Connection>,
    next_tag: u64,
    pending: VecDeque<Value>,
    events: VecDeque<Value>,
    stop: Option<Arc<AtomicBool>>,
}
impl Client {
    pub fn login(host: &str, port: u16, login: &str, password: &str) -> Result<Self> {
        let mut c = Self {
            state: crate::state::initial(),
            conn: Some(Connection::connect(host, port)?),
            next_tag: 0,
            pending: VecDeque::new(),
            events: VecDeque::new(),
            stop: None,
        };
        c.request("HELLO", json!({"caller":""}))?;
        c.request("LOGIN",json!({"login":login,"auth":password,"errorHandler":"LoginErrorHandler","foo":format!("{}",rand::random::<f64>()),"rid":"","cache":0}))?;
        let chars = c.request("CHARLIST", json!({"errorHandler":"ErrorHandler"}))?;
        anyhow::ensure!(
            !chars["chars"].as_array().is_none_or(|a| a.is_empty()),
            Rejected {
                kind: "NoChars".into(),
                text: "на аккаунте нет персонажей".into()
            }
        );
        Ok(c)
    }
    pub fn connect(
        host: &str,
        port: u16,
        login: &str,
        password: &str,
        char_index: usize,
    ) -> Result<Self> {
        let mut c = Self::login(host, port, login, password)?;
        let chars = c.state["charlist"].as_array().cloned().unwrap_or_default();
        // CHARLIST response is retained explicitly in state by absorb.
        let row = chars
            .get(char_index.min(chars.len().saturating_sub(1)))
            .cloned()
            .ok_or_else(|| {
                anyhow::anyhow!(Rejected {
                    kind: "NoChars".into(),
                    text: "на аккаунте нет персонажей".into()
                })
            })?;
        let id = row["id"].clone();
        c.state["uid"] = json!(crate::text(&id).trim_start_matches("person-"));
        c.state["stats"] = row["stats"].clone();
        c.state["char"] = row;
        c.state["wire_id"] = id.clone();
        c.request(
            "CHARSELECT",
            json!({"id":id,"errorHandler":"CharSelectErrorHandler"}),
        )?;
        c.request("GETROOM", json!({}))?;
        let wire_id = id
            .as_str()
            .map(str::to_owned)
            .unwrap_or_else(|| id.to_string());
        c.request("GETCHARINFO", json!({"id":wire_id}))?;
        if c.state["fight"] == true {
            c.send("GETBATTLEINFO", json!({}))?;
            c.send("CHARPOSITION", json!({}))?;
        }
        Ok(c)
    }
    pub fn set_stop(&mut self, stop: Arc<AtomicBool>) {
        self.stop = Some(stop);
    }
    pub fn send(&mut self, kind: &str, body: Value) -> Result<String> {
        let conn = self
            .conn
            .as_mut()
            .ok_or_else(|| anyhow::anyhow!("игровое соединение не открыто"))?;
        self.next_tag += 1;
        let tag = self.next_tag.to_string();
        let mut body = body;
        if let Some(o) = body.as_object_mut() {
            o.entry("tag").or_insert(json!(tag));
        }
        conn.send(kind, &body, None)?;
        Ok(tag)
    }
    pub fn request(&mut self, kind: &str, body: Value) -> Result<Value> {
        let tag = self.send(kind, body)?;
        let p = self.wait_tag(&[kind], &tag, Duration::from_secs(15))?;
        if p["type"] == "ERROR" {
            return Err(Rejected {
                kind: p["error"].as_str().unwrap_or("ERROR").into(),
                text: p["text"].as_str().unwrap_or("").into(),
            }
            .into());
        }
        Ok(p)
    }
    pub fn wait(&mut self, kind: &str, timeout: Duration) -> Result<Value> {
        self.wait_any(&[kind], timeout)
    }
    pub fn wait_any(&mut self, kinds: &[&str], timeout: Duration) -> Result<Value> {
        let packet = self.wait_tag(kinds, "", timeout)?;
        if packet["type"] == "ERROR" {
            return Err(Rejected {
                kind: packet["error"].as_str().unwrap_or("ERROR").into(),
                text: packet["text"].as_str().unwrap_or("").into(),
            }
            .into());
        }
        Ok(packet)
    }
    fn wait_tag(&mut self, kinds: &[&str], tag: &str, timeout: Duration) -> Result<Value> {
        let end = Instant::now() + timeout;
        loop {
            if self
                .stop
                .as_ref()
                .is_some_and(|s| s.load(Ordering::Relaxed))
            {
                anyhow::bail!("stopped");
            }
            let left = end.saturating_duration_since(Instant::now());
            if left.is_zero() {
                anyhow::bail!("сервер не прислал {}", kinds.join(" / "));
            }
            if let Some(p) = self.receive(left.min(Duration::from_millis(250)))? {
                let typ = p["type"].as_str().unwrap_or("");
                if (kinds.contains(&typ) || typ == "ERROR")
                    && (tag.is_empty() || p["tag"].is_null() || crate::text(&p["tag"]) == tag)
                {
                    return Ok(p);
                }
            }
        }
    }
    fn receive(&mut self, timeout: Duration) -> Result<Option<Value>> {
        let p = if let Some(p) = self.pending.pop_front() {
            Some(p)
        } else {
            self.conn
                .as_mut()
                .ok_or_else(|| anyhow::anyhow!("closed"))?
                .recv(timeout)?
        };
        if let Some(ref packet) = p {
            self.absorb(packet)?;
        }
        Ok(p)
    }
    fn absorb(&mut self, p: &Value) -> Result<()> {
        if p["type"] == "CHARLIST" {
            self.state["charlist"] = p["chars"].clone();
        }
        crate::state::absorb(&mut self.state, p);
        match p["type"].as_str() {
            Some("PING") => {
                let body = p
                    .get("time")
                    .map_or_else(|| json!({}), |t| json!({"time":t}));
                self.send("PONG", body)?;
            }
            Some("CHANGEROOM") => {
                self.send("GETROOM", json!({}))?;
                self.send("GETBATTLEINFO", json!({}))?;
                self.send("CHARPOSITION", json!({}))?;
            }
            Some("STARTFIGHT" | "ENDFIGHT") => {
                self.send("GETROOM", json!({}))?;
            }
            Some("CHARROUND") if self.state["room_pending"] != true => {
                self.send("CHARREADY", json!({}))?;
                self.send("CHARPOSITION", json!({}))?;
                self.send("GETCHARINFO", json!({"id":self.state["wire_id"]}))?;
            }
            _ => {}
        }
        self.events.push_back(p.clone());
        if self.events.len() > 2048 {
            self.events.pop_front();
        }
        Ok(())
    }
    pub fn pump(&mut self, timeout: Duration) -> Result<()> {
        let until = Instant::now() + timeout;
        loop {
            let left = until.saturating_duration_since(Instant::now());
            if left.is_zero() {
                break;
            }
            if self
                .receive(left.min(Duration::from_millis(250)))?
                .is_none()
                && left > Duration::from_millis(250)
            {
                continue;
            }
        }
        Ok(())
    }
    pub fn ask_room(&mut self) -> Result<()> {
        self.request("GETROOM", json!({}))?;
        Ok(())
    }
    pub fn drain_events(&mut self) -> Vec<Value> {
        self.events.drain(..).collect()
    }
    pub fn close(&mut self) {
        if let Some(mut c) = self.conn.take() {
            c.close();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{
        io::{Read, Write},
        net::TcpListener,
        thread,
    };

    fn read_packet(stream: &mut std::net::TcpStream) -> Value {
        let mut buf = Vec::new();
        let mut chunk = [0; 4096];
        loop {
            let n = stream.read(&mut chunk).unwrap();
            assert_ne!(n, 0, "client closed before request");
            buf.extend_from_slice(&chunk[..n]);
            if let Some(start) = buf.windows(8).position(|w| w == b"<packet>")
                && let Some(end) = buf[start + 8..].windows(9).position(|w| w == b"</packet>")
            {
                return crate::net::unpack(&buf[start + 8..start + 8 + end]).unwrap();
            }
        }
    }

    fn reply(stream: &mut std::net::TcpStream, request: &Value, extra: Value) {
        let kind = request["type"].as_str().unwrap();
        let mut body = extra.as_object().cloned().unwrap_or_default();
        body.insert("tag".into(), request["tag"].clone());
        stream
            .write_all(&crate::net::pack(kind, &Value::Object(body), None).unwrap())
            .unwrap();
    }

    #[test]
    fn connects_with_classic_login_order_and_loads_initial_state() {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let server = thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let hello = read_packet(&mut stream);
            assert_eq!(hello["type"], "HELLO");
            assert_eq!(hello["caller"], "");
            reply(&mut stream, &hello, json!({"version":"classic-test"}));

            let login = read_packet(&mut stream);
            assert_eq!(login["type"], "LOGIN");
            assert_eq!(login["login"], "tester");
            assert_eq!(login["auth"], "secret");
            reply(&mut stream, &login, json!({}));

            let list = read_packet(&mut stream);
            assert_eq!(list["type"], "CHARLIST");
            reply(
                &mut stream,
                &list,
                json!({"chars":[{"id":"person-42","name":"Mage","stats":{"level":3}}]}),
            );

            let select = read_packet(&mut stream);
            assert_eq!(select["type"], "CHARSELECT");
            assert_eq!(select["id"], "person-42");
            reply(&mut stream, &select, json!({}));

            let room = read_packet(&mut stream);
            assert_eq!(room["type"], "GETROOM");
            reply(
                &mut stream,
                &room,
                json!({"room":{"room_id":"7","mode":"normal","objects":[]}}),
            );

            let info = read_packet(&mut stream);
            assert_eq!(info["type"], "GETCHARINFO");
            assert_eq!(info["id"], "person-42");
            reply(
                &mut stream,
                &info,
                json!({"char":{"id":"person-42","name":"Mage","coords":{"x":4,"y":9},"stats":{"hp":12}}}),
            );
        });
        let client = Client::connect("127.0.0.1", port, "tester", "secret", 0).unwrap();
        assert_eq!(client.state["uid"], "42");
        assert_eq!(client.state["char"]["name"], "Mage");
        assert_eq!(client.state["room"]["room_id"], "7");
        assert_eq!(client.state["stats"]["hp"], 12);
        assert_eq!(crate::state::my_cell(&client.state), Some((4, 9)));
        server.join().unwrap();
    }
}
