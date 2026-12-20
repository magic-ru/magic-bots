use flate2::{Compression, write::ZlibEncoder};
use magic_bots::net::{Connection, pack};
use serde_json::{Value, json};
use std::io::{Read, Write};
use std::net::{Shutdown, TcpListener, TcpStream};
use std::thread;
use std::time::Duration;

const BEGIN: &[u8] = b"<packet>";
const END: &[u8] = b"</packet>";
const RAW_BEGIN: &[u8] = b"<rawdata>";
const RAW_END: &[u8] = b"</rawdata>";

fn pair() -> (Connection, TcpStream) {
    let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
    let addr = listener.local_addr().unwrap();
    let peer = thread::spawn(move || listener.accept().unwrap().0);
    let conn = Connection::connect("127.0.0.1", addr.port()).unwrap();
    (conn, peer.join().unwrap())
}

fn xor_head(data: &mut [u8]) {
    for byte in data.iter_mut().take(11) {
        *byte ^= 137;
    }
}

fn server_frame(payload: &[u8]) -> Vec<u8> {
    let mut enc = ZlibEncoder::new(Vec::new(), Compression::default());
    enc.write_all(payload).unwrap();
    let mut compressed = enc.finish().unwrap();
    xor_head(&mut compressed);
    [BEGIN, &compressed, END].concat()
}

#[test]
fn pack_matches_python_wire_format_and_tags() {
    let (mut conn, mut peer) = pair();
    conn.send("CHARMOVE", &json!({"path":"E"}), None).unwrap();
    let mut sent = vec![0; 1024];
    let n = peer.read(&mut sent).unwrap();
    let sent = &sent[..n];
    assert!(sent.starts_with(BEGIN) && sent.ends_with(END));
    let expected = pack("CHARMOVE", &json!({"tag":"1","path":"E"}), None).unwrap();
    assert_eq!(sent, expected);
}

#[test]
fn fragmented_binary_and_multiple_packets_preserve_order() {
    let (mut conn, mut peer) = pair();
    let attachment = b"\0\xffsound";
    let mut first_payload = RAW_BEGIN.to_vec();
    first_payload.extend_from_slice(attachment);
    first_payload.extend_from_slice(RAW_END);
    first_payload.extend_from_slice(br#"["SOUNDGET",0,{"result":200}]"#);
    let first = server_frame(&first_payload);
    let second = server_frame(br#"["PING",0,{}]"#);
    let split = BEGIN.len() + 11;
    peer.write_all(&first[..split]).unwrap();
    assert_eq!(conn.recv(Duration::from_millis(100)).unwrap(), None);
    peer.write_all(&first[split..]).unwrap();
    peer.write_all(&second).unwrap();
    let one = conn.recv(Duration::from_secs(1)).unwrap().unwrap();
    let two = conn.recv(Duration::from_secs(1)).unwrap().unwrap();
    assert_eq!(one["type"], "SOUNDGET");
    assert_eq!(one["raw_data"], json!([0, 255, 115, 111, 117, 110, 100]));
    assert_eq!(two["type"], "PING");
}

#[test]
fn large_frames_and_legacy_payload_shapes_decode() {
    let (mut conn, mut peer) = pair();
    let huge = "x".repeat(64 * 1024);
    let frame = server_frame(format!("[\"GETROOM\",42,{{\"objects\":\"{huge}\"}}]").as_bytes());
    peer.write_all(&frame).unwrap();
    let packet = conn.recv(Duration::from_secs(1)).unwrap().unwrap();
    assert_eq!(packet["objects"], huge);

    let frame = server_frame(br#"["EVENT",0,{"raw_data":"metadata"},"ignored",{"ok":true}]"#);
    peer.write_all(&frame).unwrap();
    let packet = conn.recv(Duration::from_secs(1)).unwrap().unwrap();
    assert_eq!(packet, json!({"type":"EVENT","ok":true}));
}

#[test]
fn invalid_and_truncated_frames_are_skipped_and_eof_is_reported() {
    let (mut conn, mut peer) = pair();
    let bad = server_frame(br#"["BROKEN",0,[]]"#);
    let good = server_frame(br#"["OK",0,{"tag":"8"}]"#);
    peer.write_all(&[bad, good].concat()).unwrap();
    assert_eq!(
        conn.recv(Duration::from_secs(1)).unwrap().unwrap(),
        json!({"type":"OK","tag":"8"})
    );
    peer.shutdown(Shutdown::Write).unwrap();
    assert!(conn.recv(Duration::from_secs(1)).is_err());
}

#[test]
fn send_validation_failure_keeps_stream_usable() {
    let (mut conn, mut peer) = pair();
    assert!(conn.send("UPLOAD", &json!({"raw_data": []}), None).is_err());
    conn.send("PING", &Value::Null, None).unwrap();
    let mut got = vec![0; 1024];
    let n = peer.read(&mut got).unwrap();
    assert_eq!(&got[..n], pack("PING", &json!({"tag":"2"}), None).unwrap());
}
