"""Zero-dependency Python stdlib RCON (Source RCON, Rust WebRCON) and A2S_INFO query client."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
from typing import Any


# ---- Source RCON (TCP Binary Protocol: CS2, Factorio, Minecraft) ----

_SERVERDATA_AUTH = 3
_SERVERDATA_AUTH_RESPONSE = 2
_SERVERDATA_EXECCOMMAND = 2
_SERVERDATA_RESPONSE_VALUE = 0


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("RCON socket closed unexpectedly.")
        buf.extend(chunk)
    return bytes(buf)


def _send_rcon_packet(sock: socket.socket, req_id: int, pkt_type: int, body: str) -> None:
    payload = body.encode("utf-8") + b"\x00\x00"
    packet = struct.pack("<iii", 8 + len(payload), req_id, pkt_type) + payload
    sock.sendall(packet)


def _read_rcon_packet(sock: socket.socket) -> tuple[int, int, str]:
    raw_len = _recv_exact(sock, 4)
    (pkt_len,) = struct.unpack("<i", raw_len)
    if pkt_len < 8 or pkt_len > 1024 * 1024:
        raise ValueError(f"Invalid RCON packet length: {pkt_len}")
    data = _recv_exact(sock, pkt_len)
    req_id, pkt_type = struct.unpack("<ii", data[:8])
    body = data[8:-2].decode("utf-8", errors="replace") if len(data) >= 10 else ""
    return req_id, pkt_type, body


def source_rcon_command(
    host: str,
    port: int,
    password: str,
    command: str,
    timeout: float = 5.0,
) -> str:
    """Execute a command over Valve Source RCON TCP and return the decoded response."""
    if not password:
        raise ValueError("RCON password is not configured.")
    with socket.create_connection((host, int(port)), timeout=timeout) as sock:
        sock.settimeout(timeout)
        _send_rcon_packet(sock, 1001, _SERVERDATA_AUTH, password)
        # Some servers (Source) send an empty RESPONSE_VALUE before AUTH_RESPONSE
        authed = False
        for _ in range(3):
            rid, ptype, _ = _read_rcon_packet(sock)
            if ptype == _SERVERDATA_AUTH_RESPONSE:
                if rid == -1:
                    raise PermissionError("RCON authentication failed (wrong password).")
                authed = True
                break
        if not authed:
            raise PermissionError("RCON authentication failed.")

        _send_rcon_packet(sock, 1002, _SERVERDATA_EXECCOMMAND, command)
        # Send empty RESPONSE_VALUE sentinel to detect end of multi-packet output cleanly
        _send_rcon_packet(sock, 1003, _SERVERDATA_RESPONSE_VALUE, "")
        chunks: list[str] = []
        sock.settimeout(min(timeout, 1.5))
        while True:
            try:
                rid, ptype, body = _read_rcon_packet(sock)
            except (socket.timeout, TimeoutError, ConnectionError):
                break
            if rid == 1003:
                break
            if rid == 1002 and ptype == _SERVERDATA_RESPONSE_VALUE:
                if body:
                    chunks.append(body)
        return "".join(chunks).strip()


# ---- WebRCON (RFC 6455 WebSocket JSON Protocol: Rust) ----

def _ws_recv_frame(sock: socket.socket) -> tuple[int, bytes]:
    hdr = _recv_exact(sock, 2)
    opcode = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    length = hdr[1] & 0x7F
    if length == 126:
        (length,) = struct.unpack("!H", _recv_exact(sock, 2))
    elif length == 127:
        (length,) = struct.unpack("!Q", _recv_exact(sock, 8))
    if length > 4 * 1024 * 1024:
        raise ValueError("WebRCON frame exceeds 4 MB limit.")
    mask_key = _recv_exact(sock, 4) if masked else b""
    payload = _recv_exact(sock, length) if length else b""
    if masked:
        payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return opcode, payload


def _ws_send_text(sock: socket.socket, text: str) -> None:
    data = text.encode("utf-8")
    mask = os.urandom(4)
    n = len(data)
    header = bytearray([0x81])  # FIN + text frame
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", n))
    header.extend(mask)
    masked_data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    sock.sendall(bytes(header) + masked_data)


def webrcon_command(
    host: str,
    port: int,
    password: str,
    command: str,
    timeout: float = 5.0,
) -> str:
    """Execute a command over Rust WebRCON (ws://host:port/password)."""
    if not password:
        raise ValueError("WebRCON password is not configured.")
    ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
    path = "/" + password
    with socket.create_connection((host, int(port)), timeout=timeout) as sock:
        sock.settimeout(timeout)
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{int(port)}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("utf-8"))
        resp_buf = bytearray()
        while b"\r\n\r\n" not in resp_buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("WebRCON handshake failed (connection closed).")
            resp_buf.extend(chunk)
            if len(resp_buf) > 16384:
                raise ValueError("WebRCON handshake header too large.")
        hdr_text = resp_buf.split(b"\r\n\r\n", 1)[0].decode("utf-8", errors="replace")
        status_line = hdr_text.splitlines()[0] if hdr_text else ""
        if "101" not in status_line:
            raise PermissionError(f"WebRCON authentication failed ({status_line}).")
        expected_accept = base64.b64encode(
            hashlib.sha1((ws_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        if expected_accept not in hdr_text:
            raise ConnectionError("Invalid WebRCON Sec-WebSocket-Accept header.")

        _ws_send_text(
            sock,
            json.dumps({"Identifier": 1001, "Message": command, "Name": "Sanourah"}),
        )
        sock.settimeout(min(timeout, 2.0))
        for _ in range(8):
            try:
                opcode, payload = _ws_recv_frame(sock)
            except (socket.timeout, TimeoutError, ConnectionError):
                break
            if opcode == 0x8:  # Close frame
                break
            if opcode == 0x1:
                try:
                    msg = json.loads(payload.decode("utf-8", errors="replace"))
                    if int(msg.get("Identifier", 0)) == 1001:
                        return str(msg.get("Message") or "").strip()
                except Exception:
                    return payload.decode("utf-8", errors="replace").strip()
        return ""


# ---- A2S_INFO UDP Server Query (Valve Source Engine: CS2, Rust, etc.) ----

def _read_cstr(buf: bytes, offset: int) -> tuple[str, int]:
    end = buf.find(b"\x00", offset)
    if end == -1:
        return buf[offset:].decode("utf-8", errors="replace"), len(buf)
    return buf[offset:end].decode("utf-8", errors="replace"), end + 1


def a2s_query_info(host: str, port: int, timeout: float = 2.5) -> dict[str, Any] | None:
    """Query a Source-engine server via UDP A2S_INFO. Returns dict or None on failure."""
    base_req = b"\xff\xff\xff\xffTSource Engine Query\x00"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(base_req, (host, int(port)))
            data, _ = sock.recvfrom(4096)
            if len(data) < 5 or data[:4] != b"\xff\xff\xff\xff":
                return None
            # Handle 0x41 S2C_CHALLENGE
            if data[4] == 0x41 and len(data) >= 9:
                sock.sendto(base_req + data[5:9], (host, int(port)))
                data, _ = sock.recvfrom(4096)
            if len(data) < 6 or data[:5] != b"\xff\xff\xff\xff\x49":
                return None
            pos = 6  # skip header + protocol byte
            name, pos = _read_cstr(data, pos)
            map_name, pos = _read_cstr(data, pos)
            folder, pos = _read_cstr(data, pos)
            game, pos = _read_cstr(data, pos)
            if pos + 5 > len(data):
                return None
            pos += 2  # Steam AppID (short)
            players = data[pos]
            max_players = data[pos + 1]
            bots = data[pos + 2]
            return {
                "online": True,
                "name": name,
                "map": map_name,
                "folder": folder,
                "game": game,
                "players": int(players),
                "max_players": int(max_players),
                "bots": int(bots),
            }
    except Exception:
        return None
