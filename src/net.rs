use crate::Result;
use flate2::{Compression, read::ZlibDecoder, write::ZlibEncoder};
use serde_json::{Value, json};
use std::net::{Shutdown, TcpStream, ToSocketAddrs};
use std::time::Duration;
use std::{
    collections::VecDeque,
    io::{Read, Write},
};

const BEGIN: &[u8] = b"<packet>";
const END: &[u8] = b"</packet>";
const RAW_BEGIN: &[u8] = b"<rawdata>";
const RAW_END: &[u8] = b"</rawdata>";
const MAX_FRAME_SIZE: usize = 100_485_760;

fn xor_head(data: &mut [u8]) {
    for byte in data.iter_mut().take(11) {
        *byte ^= 137;
    }
}

pub fn pack(kind: &str, body: &Value, raw: Option<&[u8]>) -> Result<Vec<u8>> {
    let mut object = body.as_object().cloned().unwrap_or_default();
    anyhow::ensure!(
        !object.contains_key("raw_data"),
        "raw_data must be passed separately"
    );
    object.entry("type").or_insert_with(|| json!(kind));
    let payload = serde_json::to_vec(&json!([kind, Value::Object(object)]))?;
    let mut prefix = Vec::new();
    if let Some(raw) = raw {
        anyhow::ensure!(
            payload.len() + raw.len() + RAW_BEGIN.len() + RAW_END.len() <= MAX_FRAME_SIZE,
            "oversized packet"
        );
        anyhow::ensure!(
            !raw.windows(RAW_END.len()).any(|w| w == RAW_END)
                && !raw.windows(END.len()).any(|w| w == END),
            "attachment contains packet delimiter"
        );
        prefix.extend_from_slice(RAW_BEGIN);
        prefix.extend_from_slice(raw);
        prefix.extend_from_slice(RAW_END);
    }
    let mut encoder = ZlibEncoder::new(Vec::new(), Compression::default());
    encoder.write_all(&payload)?;
    let mut compressed = encoder.finish()?;
    xor_head(&mut compressed);
    anyhow::ensure!(
        prefix.len() + compressed.len() <= MAX_FRAME_SIZE,
        "oversized packet"
    );
    let mut frame = Vec::with_capacity(BEGIN.len() + prefix.len() + compressed.len() + END.len());
    frame.extend_from_slice(BEGIN);
    frame.extend(prefix);
    frame.extend(compressed);
    frame.extend_from_slice(END);
    Ok(frame)
}

pub struct Connection {
    stream: TcpStream,
    buffer: Vec<u8>,
    ready: VecDeque<Value>,
    tag: u64,
}
impl Connection {
    pub fn connect(host: &str, port: u16) -> Result<Self> {
        let stream = (host, port)
            .to_socket_addrs()?
            .next()
            .ok_or_else(|| anyhow::anyhow!("host did not resolve"))?;
        let stream = TcpStream::connect_timeout(&stream, Duration::from_secs(10))?;
        stream.set_read_timeout(Some(Duration::from_secs(10)))?;
        stream.set_write_timeout(Some(Duration::from_secs(10)))?;
        Ok(Self {
            stream,
            buffer: Vec::new(),
            ready: VecDeque::new(),
            tag: 0,
        })
    }
    pub fn send(&mut self, kind: &str, body: &Value, raw: Option<&[u8]>) -> Result<()> {
        self.tag += 1;
        let mut obj = body.as_object().cloned().unwrap_or_default();
        obj.entry("tag")
            .or_insert_with(|| json!(self.tag.to_string()));
        let frame = pack(kind, &Value::Object(obj), raw)?;
        if let Err(error) = self.stream.write_all(&frame) {
            // A partial frame cannot be followed by another valid command.
            let _ = self.stream.shutdown(Shutdown::Both);
            return Err(error.into());
        }
        Ok(())
    }
    pub fn recv(&mut self, timeout: Duration) -> Result<Option<Value>> {
        if let Some(packet) = self.ready.pop_front() {
            return Ok(Some(packet));
        }
        let packets = self.drain()?;
        self.ready.extend(packets);
        if let Some(packet) = self.ready.pop_front() {
            return Ok(Some(packet));
        }
        self.stream.set_read_timeout(Some(timeout))?;
        let mut chunk = [0u8; 65536];
        match self.stream.read(&mut chunk) {
            Ok(0) => anyhow::bail!("server closed connection"),
            Ok(n) => self.buffer.extend_from_slice(&chunk[..n]),
            Err(e)
                if matches!(
                    e.kind(),
                    std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                ) =>
            {
                return Ok(None);
            }
            Err(e) => return Err(e.into()),
        }
        let packets = self.drain()?;
        self.ready.extend(packets);
        Ok(self.ready.pop_front())
    }
    fn drain(&mut self) -> Result<Vec<Value>> {
        let mut out = Vec::new();
        loop {
            let Some(start) = find(&self.buffer, BEGIN, 0) else {
                let keep = BEGIN.len() - 1;
                if self.buffer.len() > keep {
                    self.buffer.drain(..self.buffer.len() - keep);
                }
                break;
            };
            let bs = start + BEGIN.len();
            let Some(end) = find(&self.buffer, END, bs) else {
                anyhow::ensure!(
                    self.buffer.len() - bs < MAX_FRAME_SIZE + END.len(),
                    "oversized packet"
                );
                if start > 0 {
                    self.buffer.drain(..start);
                }
                break;
            };
            anyhow::ensure!(end - bs <= MAX_FRAME_SIZE, "oversized packet");
            let frame = self.buffer[bs..end].to_vec();
            self.buffer.drain(..end + END.len());
            if let Ok(packet) = unpack(&frame) {
                out.push(packet);
            }
        }
        Ok(out)
    }
    pub fn close(&mut self) {
        let _ = self.stream.shutdown(Shutdown::Both);
    }
}
fn find(hay: &[u8], needle: &[u8], from: usize) -> Option<usize> {
    hay[from..]
        .windows(needle.len())
        .position(|w| w == needle)
        .map(|p| p + from)
}
fn split_raw(data: &[u8]) -> Result<(Option<Vec<u8>>, &[u8])> {
    if !data.starts_with(RAW_BEGIN) {
        return Ok((None, data));
    }
    let end = find(data, RAW_END, RAW_BEGIN.len())
        .ok_or_else(|| anyhow::anyhow!("unterminated attachment"))?;
    Ok((
        Some(data[RAW_BEGIN.len()..end].to_vec()),
        &data[end + RAW_END.len()..],
    ))
}
pub(crate) fn unpack(frame: &[u8]) -> Result<Value> {
    let (mut raw, compressed) = split_raw(frame)?;
    let mut bytes = compressed.to_vec();
    xor_head(&mut bytes);
    let limit = MAX_FRAME_SIZE
        .checked_sub(raw.as_ref().map_or(0, Vec::len))
        .ok_or_else(|| anyhow::anyhow!("oversized attachment"))?;
    let mut decoded = Vec::new();
    ZlibDecoder::new(bytes.as_slice())
        .take(limit as u64 + 1)
        .read_to_end(&mut decoded)?;
    anyhow::ensure!(decoded.len() <= limit, "oversized compressed packet");
    let (inner, jsonbytes) = split_raw(&decoded)?;
    if let Some(att) = inner {
        anyhow::ensure!(raw.is_none(), "multiple attachments");
        raw = Some(att);
    }
    let list: Value = serde_json::from_slice(jsonbytes)?;
    let arr = list
        .as_array()
        .ok_or_else(|| anyhow::anyhow!("invalid packet"))?;
    let kind = arr
        .first()
        .and_then(Value::as_str)
        .ok_or_else(|| anyhow::anyhow!("invalid packet type"))?;
    let mut body = arr.last().cloned().unwrap_or_else(|| json!({}));
    anyhow::ensure!(body.is_object(), "invalid packet body");
    body.as_object_mut().unwrap().remove("raw_data");
    if let Some(raw) = raw {
        body["raw_data"] = json!(raw);
    }
    body["type"] = json!(kind);
    Ok(body)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn large_server_reply_includes_recipient_before_body() {
        let objects = "a".repeat(64 * 1024);
        let mut encoder = ZlibEncoder::new(Vec::new(), Compression::default());
        serde_json::to_writer(&mut encoder, &json!(["GETROOM",42,{"objects":objects}])).unwrap();
        let mut frame = encoder.finish().unwrap();
        xor_head(&mut frame);
        let packet = unpack(&frame).unwrap();
        assert_eq!(packet["type"], "GETROOM");
        assert_eq!(packet["objects"], objects);
    }

    #[test]
    fn packet_round_trip_and_xor_header() {
        let frame = pack("CHARMOVE", &json!({"tag":"7","path":"E"}), None).unwrap();
        assert!(frame.starts_with(BEGIN) && frame.ends_with(END));
        let packet = unpack(&frame[BEGIN.len()..frame.len() - END.len()]).unwrap();
        assert_eq!(packet["type"], "CHARMOVE");
        assert_eq!(packet["tag"], "7");
        assert_eq!(packet["path"], "E");
    }

    #[test]
    fn raw_data_is_a_separate_prefix_and_round_trips() {
        let frame = pack("UPLOAD", &json!({"tag":"2"}), Some(&[0, 1, 2, 255])).unwrap();
        let packet = unpack(&frame[BEGIN.len()..frame.len() - END.len()]).unwrap();
        assert_eq!(packet["raw_data"], json!([0, 1, 2, 255]));
    }

    #[test]
    fn rejects_attachment_delimiters_and_reserved_field() {
        assert!(pack("X", &json!({}), Some(END)).is_err());
        assert!(pack("X", &json!({"raw_data": []}), None).is_err());
    }
}
