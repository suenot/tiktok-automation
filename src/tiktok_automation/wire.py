"""TikTok's chat protocol: the few protobuf messages this package reads, and the requests it repeats. No network and no browser here.

A layout names the fields of a message by their numbers. A field that a layout does not name is skipped, so TikTok can add new ones.
"""

from dataclasses import dataclass
import zlib

LIST, HISTORY, SEND = 203, 301, 100  # commands: conversations with their newest messages, the messages of one conversation, one new message
NEWS = range(500, 510)               # what TikTok tells on its own: new messages, conversations read on another device
OLDER = 1
NEWEST = 2**63 - 1                   # the place in a conversation after its last message
HISTORY_PAGE = 20
MAX_PAYLOAD = 32 * 1024 * 1024       # a compressed answer may not grow past this


@dataclass(frozen=True)
class Many:
    """A field that repeats."""
    of: object


PAIR = {1: ("key", str), 2: ("value", str)}
MESSAGE = {1: ("conversation_id", str), 3: ("id", int), 4: ("index", int), 6: ("type", int), 7: ("sender", int), 8: ("content", str),
           9: ("ext", dict), 10: ("create_time", int), 12: ("status", int)}
PARTICIPANTS = {1: ("participants", Many({1: ("user_id", int)}))}
CORE = {5: ("name", str), 8: ("inbox_type", int), 11: ("ext", dict)}
SETTING = {9: ("ext", dict), 17: ("read_badge_count", int)}
CONVERSATION = {1: ("id", str), 2: ("short_id", int), 3: ("type", int), 6: ("first_page", PARTICIPANTS), 8: ("is_participant", int), 9: ("inbox_type", int),
                11: ("badge_count", int), 50: ("core", CORE), 51: ("setting", SETTING)}
LISTED = {1: ("messages", Many(MESSAGE)), 2: ("conversations", Many(CONVERSATION)), 4: ("next_cursor", int), 5: ("has_more", int), 9: ("packed", Many(bytes))}
PAGED = {1: ("messages", Many(MESSAGE)), 2: ("next_cursor", int), 3: ("has_more", int), 4: ("packed", Many(bytes))}
SENT = {1: ("id", int), 3: ("status", int), 4: ("client_id", str)}
LETTER = {1: ("conversation_id", str), 4: ("content", str), 8: ("client_id", str)}
ANSWER = {1: ("command", int), 2: ("sequence", int), 3: ("status", int),
          6: ("body", {LIST: ("list", LISTED), HISTORY: ("history", PAGED), SEND: ("send", SENT)})}
REQUEST = {1: ("command", int), 2: ("sequence", int), 6: ("inbox_type", int), 8: ("body", {SEND: ("send", LETTER)})}
FRAME = {8: ("payload", bytes)}


def varint(data: bytes, at: int) -> tuple[int, int]:
    value = 0
    for shift in range(0, 70, 7):
        if at >= len(data):
            break
        byte, at = data[at], at + 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value & (2**64 - 1), at
    raise ValueError("not a protobuf number")


def fields(data: bytes):
    """Every field of a message: its number, its value, and its bytes as they came."""
    at = 0
    while at < len(data):
        start = at
        key, at = varint(data, at)
        number, kind = key >> 3, key & 7
        if kind == 0:
            value, at = varint(data, at)
        elif kind in (1, 2, 5):
            size, at = varint(data, at) if kind == 2 else ({1: 8, 5: 4}[kind], at)
            value, at = data[at:at + size], at + size
        else:
            raise ValueError("not a protobuf message")
        if at > len(data) or not number:
            raise ValueError("not a protobuf message")
        yield number, value, data[start:at]


def empty(kind):
    if isinstance(kind, Many):
        return []
    return {name: empty(of) for name, of in kind.values()} if isinstance(kind, dict) else kind()


def read(kind, value):
    if isinstance(value, int) != (kind is int):
        raise ValueError("a field of another type")
    if isinstance(kind, dict):
        return decode(kind, value)
    return value.decode("utf-8", "replace") if kind is str else value


def decode(layout: dict, data: bytes) -> dict:
    """A dictionary with every field of the layout, the missing ones empty. ValueError when the bytes are something else."""
    found = empty(layout)
    for number, value, _ in fields(data):
        if number not in layout:
            continue
        name, kind = layout[number]
        if isinstance(kind, Many):
            found[name].append(read(kind.of, value))
        elif kind is dict:
            pair = read(PAIR, value)
            found[name][pair["key"]] = pair["value"]
        else:
            found[name] = read(kind, value)
    return found


def packed(value: int) -> bytes:
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    return bytes(out) + bytes([value])


def field(number: int, value: int | str | bytes) -> bytes:
    if isinstance(value, int):
        return packed(number << 3) + packed(value)
    value = value.encode() if isinstance(value, str) else value
    return packed(number << 3 | 2) + packed(len(value)) + value


def replaced(data: bytes, changes: dict[int, bytes]) -> bytes:
    """The same message with some fields swapped, everything else byte for byte as the page wrote it."""
    left, out = dict(changes), []
    for number, _, raw in fields(data):
        out.append(left.pop(number, b"") if number in changes else raw)
    return b"".join([*out, *left.values()])


def repeated(template: bytes, command: int, sequence: int, inbox_type: int, body: bytes) -> bytes:
    """One of the page's own requests, asking for something else."""
    return replaced(template, {1: field(1, command), 2: field(2, sequence), 6: field(6, inbox_type), 8: field(8, field(command, body))})


def list_request(template: bytes, sequence: int, inbox_type: int, cursor: int) -> bytes:
    return repeated(template, LIST, sequence, inbox_type, field(1, cursor))


def history_request(template: bytes, sequence: int, inbox_type: int, conversation: dict, anchor: int) -> bytes:
    body = field(1, conversation["id"]) + field(2, conversation["type"]) + field(3, conversation["short_id"])
    return repeated(template, HISTORY, sequence, inbox_type, body + field(4, OLDER) + field(5, anchor) + field(6, HISTORY_PAGE))


def framed(layout: dict, frame: bytes | str) -> dict | None:
    """The request or answer inside a WebSocket frame. None for a heartbeat and for anything unknown."""
    try:
        payload = decode(FRAME, frame.encode() if isinstance(frame, str) else frame)["payload"]
        if payload[:2] == b"\x1f\x8b":
            unpacking = zlib.decompressobj(31)
            payload = unpacking.decompress(payload, MAX_PAYLOAD)
            if not unpacking.eof:
                return None  # too large, or cut short
        return decode(layout, payload) if payload else None
    except (ValueError, zlib.error):
        return None
