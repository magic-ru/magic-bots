import socket
import unittest
import zlib
from unittest.mock import patch

from magic_bots import net


def frame(payload):
    compressed = zlib.compress(payload)
    prefix = bytes(value ^ 137 for value in compressed[:11])
    return b"<packet>" + prefix + compressed[11:] + b"</packet>"


class ProtocolTransportTests(unittest.TestCase):
    def setUp(self):
        socket_a, self.peer = socket.socketpair()
        self.addCleanup(socket_a.close)
        self.addCleanup(self.peer.close)
        self.peer.settimeout(1)
        self.conn = net.Connection.__new__(net.Connection)
        self.conn.sock, self.conn.buf, self.conn.tag = socket_a, b"", 0

    def test_explicit_upload_puts_the_attachment_before_compressed_json(self):
        attachment = b"\x00\x80\xff"
        returned = self.conn.send("SOUNDSET", {"text": "test"}, raw_data=attachment)
        json_frame = frame(b'["SOUNDSET",{"text":"test","tag":"1","type":"SOUNDSET"}]')
        expected = b"<packet><rawdata>" + attachment + b"</rawdata>" + json_frame[8:]

        self.assertEqual(self.peer.recv(1024), expected)
        self.assertEqual(returned, {"text": "test", "tag": "1"})

    def test_wire_reply_preserves_binary_across_stream_fragments(self):
        attachment = b"\x00\xffsound"
        packet = frame(b'<rawdata>' + attachment + b'</rawdata>["SOUNDGET",0,{"result":200}]')
        next_packet = frame(b'["PING",0,{}]')

        self.peer.sendall(packet[:11])
        self.assertEqual(self.conn.poll(1), [])
        self.peer.sendall(packet[11:] + next_packet)

        self.assertEqual(self.conn.poll(1), [
            ("SOUNDGET", {"result": 200, "raw_data": attachment}),
            ("PING", {}),
        ])

    def test_legacy_outer_attachment_is_still_decoded(self):
        packet = frame(b'["SOUNDGET",0,{"result":200}]')
        self.peer.sendall(b"<packet><rawdata>\x00</rawdata>" + packet[8:])

        self.assertEqual(self.conn.poll(1), [("SOUNDGET", {"result": 200, "raw_data": b"\x00"})])

    def test_ordinary_packets_do_not_gain_an_attachment(self):
        self.conn.send("BUGREPORT", {"report": "example"})
        self.assertEqual(self.peer.recv(1024),
                         frame(b'["BUGREPORT",{"report":"example","tag":"1","type":"BUGREPORT"}]'))

    def test_over_limit_frame_stops_decoding(self):
        reply = frame(b'["SOUNDGET",{"unused":"' + b"x" * 160 + b'"}]')
        self.peer.sendall(reply)

        with patch.object(net, "MAX_FRAME_SIZE", 128):
            with self.assertRaisesRegex(ConnectionError, "слишком большой пакет"):
                self.conn.poll(1)

    def test_incomplete_over_limit_wire_frame_stops_decoding(self):
        self.peer.sendall(b"<packet>" + b"x" * 32)

        with patch.object(net, "MAX_FRAME_SIZE", 16):
            with self.assertRaisesRegex(ConnectionError, "слишком большой пакет"):
                self.conn.poll(1)

    def test_raw_data_json_key_is_not_exposed_as_an_attachment(self):
        self.peer.sendall(frame(b'["SOUNDGET",{"raw_data":"metadata"}]'))

        self.assertEqual(self.conn.poll(1), [("SOUNDGET", {})])
