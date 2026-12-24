"""The bytes of TikTok's chat protocol."""

import gzip

import pytest

from direct_page import answer, chat, encode, frame, raw_message, template
from tiktok_automation import wire


def test_a_message_by_hand():
    # Field numbers and types as the page's own schema has them.
    data = (b"\x0a\x030:1" + b"\x18\xab\x02" + b"\x20\x05" + b"\x30\x07" + b"\x38\x64" + b'\x42\x0d{"text":"hi"}' + b"\x4a\x0a\x0a\x05s:key\x12\x01v"
            + b"\x50\xe8\x07" + b"\x60\x01" + b"\xa2\x06\x03new")
    assert wire.decode(wire.MESSAGE, data) == {"conversation_id": "0:1", "id": 299, "index": 5, "type": 7, "sender": 100, "content": '{"text":"hi"}',
                                               "ext": {"s:key": "v"}, "create_time": 1000, "status": 1}


def test_missing_fields_are_empty_and_two_answers_share_nothing():
    first, second = wire.decode(wire.LISTED, b""), wire.decode(wire.LISTED, b"")
    assert first == {"messages": [], "conversations": [], "next_cursor": 0, "has_more": 0, "packed": []}
    first["messages"].append(1)
    assert second["messages"] == []


@pytest.mark.parametrize("data", [b"<html>private</html>", b"\x08", b"\x42\x7fshort", b"\x00\x01", b"\x0a\x01\xff" * 2 + b"\x0b", b"\x08\xff" + b"\xff" * 12, b"\x18\x01" + b"\x1a\x01x"])
def test_other_bytes_are_refused(data):
    with pytest.raises(ValueError):
        wire.decode(wire.MESSAGE, data)


def test_numbers_of_every_size():
    for value in (0, 1, 127, 128, 300, 7_123_456_789_012_345_678, wire.NEWEST, 2**64 - 1):
        assert wire.decode({3: ("n", int)}, wire.field(3, value)) == {"n": value}


def test_a_repeated_request_differs_only_in_what_is_asked():
    page = template(3)
    asked = wire.list_request(page, 50_001, 3, 40)
    before, after = list(wire.fields(page)), list(wire.fields(asked))
    assert [number for number, _, _ in after] == [number for number, _, _ in before]
    assert [a for a, b in zip(after, before) if a != b] == [(2, 50_001, wire.field(2, 50_001)), (8, wire.field(203, wire.field(1, 40)), wire.field(8, wire.field(203, wire.field(1, 40))))]
    history = wire.history_request(page, 50_002, 0, {"id": "0:1:1:2", "type": 1, "short_id": 77}, wire.NEWEST)
    body = b"\x0a\x070:1:1:2" + b"\x10\x01" + b"\x18\x4d" + b"\x20\x01" + b"\x28" + b"\xff" * 8 + b"\x7f" + b"\x30\x14"
    assert {number: value for number, value, _ in wire.fields(history)} | {8: None} == {number: value for number, value, _ in wire.fields(page)} | {1: 301, 2: 50_002, 6: 0, 8: None}
    assert dict((number, value) for number, value, _ in wire.fields(history))[8] == wire.field(301, body)


def test_websocket_frames():
    news = answer(500)
    assert wire.framed(wire.ANSWER, frame(news))["command"] == wire.framed(wire.ANSWER, frame(news, packed=False))["command"] == 500
    assert wire.framed(wire.ANSWER, wire.field(13, 1)) is None  # a heartbeat
    for broken in (b"\xff\xff", "text", wire.field(8, b"\x1f\x8bnothing"), wire.field(8, b"<html>")):
        assert wire.framed(wire.ANSWER, broken) is None


def test_a_compressed_frame_cannot_fill_the_memory(monkeypatch):
    monkeypatch.setattr(wire, "MAX_PAYLOAD", 1000)
    huge = wire.field(1, 500) + wire.field(3, 0) + wire.field(6, b"\x00" * 10_000_000)
    assert wire.framed(wire.ANSWER, wire.field(8, gzip.compress(huge))) is None
    # Cut exactly between two fields, the first part would read as a whole answer.
    monkeypatch.setattr(wire, "MAX_PAYLOAD", len(wire.field(1, 500)))
    assert wire.framed(wire.ANSWER, wire.field(8, gzip.compress(huge))) is None
    assert wire.framed(wire.ANSWER, wire.field(8, gzip.compress(answer(500))[:-9])) is None


def test_the_invented_answers_are_the_same_protocol():
    raw = raw_message(1, 1000, conversation=chat("200"))
    assert wire.decode(wire.MESSAGE, encode(wire.MESSAGE, raw)) == raw
