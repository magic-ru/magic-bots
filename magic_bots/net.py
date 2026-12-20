"""Транспорт игрового протокола Magic.

Пакет: <packet> + zlib-сжатый JSON [тип, объект], первые 11 байт сжатых данных
закрыты XOR 137, закрывается </packet>. Клиент отправляет двоичное вложение перед
сжатым JSON, а сервер обычно сжимает вложение вместе с JSON.
"""
import json
import math
import socket
import zlib
from contextlib import suppress

BEGIN, END = b"<packet>", b"</packet>"
RAW_BEGIN, RAW_END = b"<rawdata>", b"</rawdata>"
MAX_FRAME_SIZE = 100_485_760  # предел буфера в серверном Poller


def xor_head(data):
    """Первые 11 байт закрыты XOR 137, дальше обычный zlib."""
    b = bytearray(data)
    for i in range(min(11, len(b))):
        b[i] ^= 137
    return bytes(b)


def pack(kind, obj, *, raw_data=None):
    obj = dict(obj)
    if "raw_data" in obj:
        raise ValueError("вложение передаётся параметром raw_data")
    obj.setdefault("type", kind)
    payload = json.dumps(
        [kind, obj], ensure_ascii=False, allow_nan=False, separators=(",", ":"),
    ).encode("utf-8")
    prefix = b""
    if raw_data is not None:
        if not isinstance(raw_data, bytes):
            raise TypeError("raw_data должен быть bytes")
        if len(payload) + len(raw_data) + len(RAW_BEGIN) + len(RAW_END) > MAX_FRAME_SIZE:
            raise ValueError("слишком большой пакет")
        if RAW_END in raw_data or END in raw_data:
            raise ValueError("вложение содержит границу пакета")
        prefix = RAW_BEGIN + raw_data + RAW_END
    elif len(payload) > MAX_FRAME_SIZE:
        raise ValueError("слишком большой пакет")
    body = xor_head(zlib.compress(payload))
    if len(body) + len(prefix) > MAX_FRAME_SIZE:
        raise ValueError("слишком большой пакет")
    return BEGIN + prefix + body + END


def _split_raw(payload):
    if not payload.startswith(RAW_BEGIN):
        return None, payload
    attachment, mark, body = payload[len(RAW_BEGIN):].partition(RAW_END)
    if not mark:
        raise ValueError("вложение не закрыто")
    return attachment, body


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("неконечное число в JSON")
    return number


def _unpack(body):
    attachment, body = _split_raw(body)
    decompressor = zlib.decompressobj()
    limit = MAX_FRAME_SIZE - len(attachment or b"")
    decoded = decompressor.decompress(xor_head(body), limit + 1)
    if len(decoded) > limit or decompressor.unconsumed_tail:
        raise ConnectionError("слишком большой пакет")
    if not decompressor.eof:
        raise ValueError("сжатый пакет не завершён")
    packed_attachment, decoded = _split_raw(decoded)
    if packed_attachment is not None:
        if attachment is not None:
            raise ValueError("два вложения в одном пакете")
        attachment = packed_attachment
    packet = json.loads(decoded.decode("utf-8"), parse_float=_finite_float, parse_constant=_finite_float)
    if not isinstance(packet, list) or not packet or not isinstance(packet[0], str):
        raise ValueError("неверный тип пакета")
    data = packet[-1] if len(packet) > 1 else {}
    if not isinstance(data, dict):
        raise ValueError("неверное тело пакета")
    data.pop("raw_data", None)
    if attachment is not None:
        data["raw_data"] = attachment
    return packet[0], data


class Connection:
    """Сокет с разбором потока на пакеты. Ничего не знает об игре."""

    def __init__(self, host, port, timeout=10):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b""
        self.tag = 0

    def send(self, kind, params=None, *, raw_data=None):
        self.tag += 1
        obj = dict(params or {})
        obj.setdefault("tag", str(self.tag))
        frame = pack(kind, obj, raw_data=raw_data)
        try:
            self.sock.sendall(frame)
        except OSError:
            self.close()
            raise
        return obj

    def poll(self, timeout=None):
        """Читает всё, что пришло, и возвращает список (тип, данные)."""
        previous_timeout = self.sock.gettimeout()
        timeout_changed = timeout is not None and timeout != previous_timeout
        if timeout_changed:
            self.sock.settimeout(timeout)
        try:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("сервер закрыл соединение")
            self.buf += chunk
        except (socket.timeout, BlockingIOError):
            pass
        finally:
            if timeout_changed:
                with suppress(OSError):
                    self.sock.settimeout(previous_timeout)
        return self._drain()

    def _drain(self):
        out = []
        while True:
            start = self.buf.find(BEGIN)
            if start < 0:
                self.buf = self.buf[-(len(BEGIN) - 1):]
                break
            body_start = start + len(BEGIN)
            end = self.buf.find(END, body_start)
            if end < 0:
                if len(self.buf) - body_start > MAX_FRAME_SIZE + len(END) - 1:
                    self.buf = b""
                    raise ConnectionError("слишком большой пакет")
                if start:
                    self.buf = self.buf[start:]
                break
            if end - body_start > MAX_FRAME_SIZE:
                self.buf = b""
                raise ConnectionError("слишком большой пакет")
            body = self.buf[body_start:end]
            self.buf = self.buf[end + len(END):]
            try:
                out.append(_unpack(body))
            except (ValueError, RecursionError, zlib.error):
                continue
        return out

    def close(self):
        with suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)
        with suppress(OSError):
            self.sock.close()
