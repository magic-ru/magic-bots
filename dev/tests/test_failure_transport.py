import socket
import unittest
import zlib

from magic_bots import net


def server_frame(payload):
    compressed = zlib.compress(payload)
    header = bytes(value ^ 137 for value in compressed[:11])
    return net.BEGIN + header + compressed[11:] + net.END


class FailureTransportTests(unittest.TestCase):
    def make_pair(self):
        client, peer = socket.socketpair()
        self.addCleanup(client.close)
        self.addCleanup(peer.close)
        peer.settimeout(0.25)
        conn = net.Connection.__new__(net.Connection)
        conn.sock, conn.buf, conn.tag = client, b"", 0
        return conn, peer

    def assert_split_packet(self, frame, split, expected):
        conn, peer = self.make_pair()
        peer.sendall(frame[:split])
        self.assertEqual(conn.poll(0.25), [])
        peer.sendall(frame[split:])
        self.assertEqual(conn.poll(0.25), [expected])

    def test_fragmented_json_packet(self):
        frame = server_frame('["CHATMESSAGE",0,{"text":"Мир","tag":"8"}]'.encode())
        expected = ("CHATMESSAGE", {"text": "Мир", "tag": "8"})
        for boundary, split in (
            ("inside_opening_marker", 3),
            ("before_compressed_header", len(net.BEGIN)),
            ("inside_zlib_header", len(net.BEGIN) + 1),
            ("at_xor_boundary", len(net.BEGIN) + 11),
            ("inside_zlib_checksum", len(frame) - len(net.END) - 2),
            ("inside_closing_marker", len(frame) - 3),
        ):
            with self.subTest(boundary=boundary):
                self.assert_split_packet(frame, split, expected)

    def test_fragmented_binary_prefix(self):
        attachment = b"\0\xffsound"
        json_frame = server_frame(b'["SOUNDGET",0,{"result":200}]')
        begin_raw = len(net.BEGIN)
        begin_attachment = begin_raw + len(net.RAW_BEGIN)
        end_attachment = begin_attachment + len(attachment)
        end_raw = end_attachment + len(net.RAW_END)
        frame = (net.BEGIN + net.RAW_BEGIN + attachment + net.RAW_END
                 + json_frame[len(net.BEGIN):])
        expected = ("SOUNDGET", {"result": 200, "raw_data": attachment})
        for boundary, split in (
            ("inside_raw_opening_marker", begin_raw + 4),
            ("at_attachment_start", begin_attachment),
            ("inside_attachment", begin_attachment + 2),
            ("inside_raw_closing_marker", end_attachment + 4),
            ("before_following_json", end_raw),
        ):
            with self.subTest(boundary=boundary):
                self.assert_split_packet(frame, split, expected)

    def test_single_byte_fragments_reassemble_compressed_attachment(self):
        conn, peer = self.make_pair()
        frame = server_frame(b'<rawdata>\x00\xff</rawdata>["SOUNDGET",0,{}]')

        for byte in frame[:-1]:
            peer.sendall(bytes([byte]))
            self.assertEqual(conn.poll(0.25), [])

        peer.sendall(frame[-1:])
        self.assertEqual(conn.poll(0.25), [("SOUNDGET", {"raw_data": b"\x00\xff"})])

    def test_coalesced_replies_keep_tag_order(self):
        conn, peer = self.make_pair()
        expected = [("GETCHARINFO", {"tag": tag}) for tag in ("4", "5", "6")]
        peer.sendall(b"".join(net.pack(kind, info) for kind, info in expected))

        packets = conn.poll(0.25)

        received = [(kind, {"tag": info["tag"]}) for kind, info in packets]
        self.assertEqual(received, expected)

    def test_completed_packet_is_delivered_ahead_of_partial_reply(self):
        conn, peer = self.make_pair()
        first = server_frame(b'["PING",0,{}]')
        second = server_frame(b'["GETROOM",0,{"room_id":2}]')
        peer.sendall(first + second[:-2])
        self.assertEqual(conn.poll(0.25), [("PING", {})])
        peer.sendall(second[-2:])
        self.assertEqual(conn.poll(0.25), [("GETROOM", {"room_id": 2})])

    def test_unframed_prefix_preserves_partial_opening_marker(self):
        conn, peer = self.make_pair()
        frame = server_frame(b'["HELLO",0,{"version":"0.0.14"}]')
        peer.sendall(b"\x00\r\n" + frame[:4])
        self.assertEqual(conn.poll(0.25), [])
        peer.sendall(frame[4:])
        self.assertEqual(conn.poll(0.25), [("HELLO", {"version": "0.0.14"})])

    def test_nonblocking_poll_can_be_idle(self):
        conn, _ = self.make_pair()
        self.assertEqual(conn.poll(0), [])

    def test_receive_timeout_applies_to_one_poll(self):
        frame = server_frame(b'["PING",0,{}]')
        for original, override, received in (
            (0.75, 0, False),
            (0, 0.01, False),
            (None, 0.25, True),
        ):
            with self.subTest(original=original, override=override):
                conn, peer = self.make_pair()
                conn.sock.settimeout(original)
                if received:
                    peer.sendall(frame)

                self.assertEqual(conn.poll(override), [("PING", {})] if received else [])
                self.assertEqual(conn.sock.gettimeout(), original)

    def test_empty_polls_preserve_partial_frame(self):
        frame = server_frame(b'["GETROOM",0,{"room_id":3}]')
        for timeout in (0, 0.01):
            with self.subTest(timeout=timeout):
                conn, peer = self.make_pair()
                peer.sendall(frame[:14])
                self.assertEqual(conn.poll(0.25), [])

                self.assertEqual(conn.poll(timeout), [])

                peer.sendall(frame[14:])
                self.assertEqual(conn.poll(0.25), [("GETROOM", {"room_id": 3})])

    def test_peer_shutdown_delivers_complete_final_packet(self):
        conn, peer = self.make_pair()
        peer.sendall(server_frame(b'["GOODBYE",0,{}]'))
        peer.shutdown(socket.SHUT_WR)

        self.assertEqual(conn.poll(0.25), [("GOODBYE", {})])
        with self.assertRaises(ConnectionError):
            conn.poll(0.25)

    def test_peer_shutdown_reports_truncated_final_packet(self):
        conn, peer = self.make_pair()
        frame = server_frame(b'["GETROOM",0,{"room_id":3}]')
        peer.sendall(frame[:-2])
        peer.shutdown(socket.SHUT_WR)

        self.assertEqual(conn.poll(0.25), [])
        with self.assertRaises(ConnectionError):
            conn.poll(0.25)

    def test_peer_eof_preserves_socket_timeout(self):
        conn, peer = self.make_pair()
        conn.sock.settimeout(0.75)
        peer.shutdown(socket.SHUT_WR)

        with self.assertRaisesRegex(ConnectionError, "сервер закрыл"):
            conn.poll(0)
        self.assertEqual(conn.sock.gettimeout(), 0.75)

    def test_close_during_receive_preserves_disconnect_error(self):
        conn, _ = self.make_pair()

        class ClosedReader(socket.socket):
            def recv(self, size):
                conn.close()
                return b""

        conn.sock = ClosedReader(fileno=conn.sock.detach())
        self.addCleanup(conn.close)
        with self.assertRaisesRegex(ConnectionError, "сервер закрыл"):
            conn.poll(0.25)

    def test_close_reaches_peer_with_an_outstanding_socket_reference(self):
        conn, peer = self.make_pair()
        with conn.sock.dup():
            conn.close()
            self.assertEqual(peer.recv(1), b"")
        conn.close()

    def test_bad_reply_does_not_replace_valid_state(self):
        for reason, damaged in (
            ("invalid_utf8", server_frame(b'["GETCHARINFO",0,{"name":"\xff"}]')),
            ("incomplete_json", server_frame(b'["GETCHARINFO",0,{"name":')),
            ("missing_type", server_frame(b'[]')),
            ("non_object_body", server_frame(b'["GETCHARINFO",0,[]]')),
            ("short_compressed_record", net.BEGIN + b"\0" + net.END),
        ):
            with self.subTest(reason=reason):
                conn, peer = self.make_pair()
                peer.sendall(damaged + server_frame(b'["GETCHARINFO",0,{"level":6}]'))

                self.assertEqual(conn.poll(0.25), [("GETCHARINFO", {"level": 6})])

    def test_nonfinite_numeric_replies_are_skipped(self):
        for number in (b"NaN", b"Infinity", b"-Infinity", b"1e309", b"-1e309"):
            with self.subTest(number=number):
                conn, peer = self.make_pair()
                damaged = server_frame(b'["STATSSET",0,{"stats":{"hp":' + number + b'}}]')
                valid = server_frame(b'["STATSSET",0,{"stats":{"hp":4.5e0}}]')
                peer.sendall(damaged + valid)

                self.assertEqual(conn.poll(0.25), [("STATSSET", {"stats": {"hp": 4.5}})])

    def test_nonfinite_numeric_requests_send_no_bytes(self):
        for number in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(number=number):
                conn, peer = self.make_pair()
                peer.setblocking(False)

                with self.assertRaises(ValueError):
                    conn.send("CHARPOSITION", {"x": number, "y": 2})

                with self.assertRaises(BlockingIOError):
                    peer.recv(1)

    def test_incomplete_send_stops_stream_before_any_next_command(self):
        conn, peer = self.make_pair()
        conn.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        conn.sock.settimeout(0.05)
        attachment = b"\x00" * 128_000
        expected = net.pack("SOUNDSET", {"tag": "1"}, raw_data=attachment)

        with self.assertRaises(TimeoutError):
            conn.send("SOUNDSET", raw_data=attachment)

        partial = peer.recv(8192)
        self.assertTrue(partial.startswith(net.BEGIN))
        self.assertEqual(conn.sock.fileno(), -1)
        while chunk := peer.recv(8192):
            partial += chunk
        self.assertLess(len(partial), len(expected))
        with self.assertRaises(OSError):
            conn.send("PING")

    def test_invalid_request_keeps_connection_usable(self):
        conn, peer = self.make_pair()
        with self.assertRaises(TypeError):
            conn.send("SOUNDSET", raw_data="not bytes")

        sent = conn.send("PING")
        self.assertEqual(peer.recv(1024), net.pack("PING", sent))
