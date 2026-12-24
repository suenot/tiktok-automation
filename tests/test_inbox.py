"""Direct messages against an invented mailbox: reading, refusals and the HTTP answers an inbox application relies on."""

import asyncio
from contextlib import asynccontextmanager
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer
from inbox_automation import InboxError, service as module
from inbox_automation.service import Service, application
from inbox_automation.state import State

from direct_page import ANN, BOB, HTML, ME, Context, Mailbox, Page, Request, answer, chat, frame, raw_chat, raw_message, template
from tiktok_automation import inbox, inbox_parse as parse, wire
from tiktok_automation.inbox import HOME, NETWORK, TikTok, blocked, main, signed_in

TOKEN = "t" * 32
MAX, LEE = {"id": ME, "handle": "max", "name": "Max Owner"}, {"id": ANN, "handle": "ann_lee", "name": "Ann Lee"}
BUSY = chat(ANN)  # the conversation with a long history


def full():
    others = [raw_chat(chat(1000 + n), [raw_message(n, 1000 * n + 1000, by=1000 + n)], members=(ME, 1000 + n)) for n in range(40)]
    # Three messages share each second, so only their milliseconds and places order them.
    return Mailbox(*others, raw_chat(BUSY, [raw_message(100 + n, 500_000 + 333 * n, ME if n % 2 else ANN, f"text {n}") for n in range(60)], unread=2),
                   raw_chat("7300000000000000001", [raw_message(1, 400_000, BOB, "hello all")], inbox=1, members=(ME, ANN, BOB), kind=2, name="Trip"),
                   raw_chat(chat(BOB), [raw_message(2, 300_000, BOB)], inbox=3, members=(ME, BOB), stranger=ME))


@pytest.fixture
def page():
    return Page(full())


async def opened(page):
    return await TikTok(Context(page), timeout=0.2).open()


async def code(call):
    with pytest.raises(InboxError) as failure:
        await call
    assert "private" not in failure.value.message
    return failure.value.code


@pytest.mark.parametrize("packed", [False, True])
async def test_identity_and_paging_through_conversations(page, packed):
    page.mailbox.packed = packed
    client = await opened(page)
    assert (client.me, client.handle, client.name) == (ME, "max", "Max Owner")
    found = await client.conversations(43)
    assert len({c["id"] for c in found}) == 43
    assert [(c["id"], c["title"], c["unread"], c["group"], c["can_reply"], c["folder"]) for c in found[:3]] == [
        (BUSY, "Ann Lee", 2, False, True, "inbox"), ("7300000000000000001", "Trip", 0, True, True, "inbox"), (chat(BOB), "bob", 0, False, False, "requests")]
    assert found[1]["last_message"]["text"] == "hello all" and found[1]["participants"] == [LEE, {"id": BOB, "handle": "bob", "name": "bob"}]
    assert found[3]["title"] == "TikTok"  # TikTok did not say who this is
    assert len(await client.conversations(5)) == 5


async def test_names_are_asked_for_once(page):
    client = await opened(page)
    await client.messages(BUSY)
    await client.messages(BUSY)
    assert [count for name, count in page.mailbox.asked if name == "names"] == [1]


@pytest.mark.parametrize("people", [["another form"], {"users": ["another form", None]}, {"users": "another form"}, {"users": 7}, {"users": {"a": {"im_user_profile": "x"}}}])
async def test_a_message_is_not_lost_without_names(page, people):
    client = await opened(page)
    page.mailbox.people = lambda _: people
    assert (await client.messages(BUSY, 2))[1]["sender"] == {"id": ANN, "handle": "", "name": "TikTok"}


async def test_nobody_is_signed_in_or_the_page_changed(page):
    page.viewer = {}
    assert await code(opened(page)) == "SIGNED_OUT"
    page.viewer = None
    assert await code(opened(page)) == "PAGE_CHANGED"
    page.viewer, page.inboxes = {"id": ME, "handle": "max", "name": None}, ()
    assert await code(opened(page)) == "PAGE_CHANGED"
    page.url = HOME + "login?lang=en"
    assert await code(opened(page)) == "SIGNED_OUT"
    context = Context(page)
    assert await signed_in(context)
    context.signed_in = False
    assert not await signed_in(context)


async def test_a_captcha_is_named(page):
    class Shown:
        first = property(lambda self: self)
        count = lambda self: asyncio.sleep(0, 1)
        nth = lambda self, _: self
        is_visible = lambda self: asyncio.sleep(0, True)

    page.inboxes, page.locator = (), lambda _: Shown()
    assert await code(opened(page)) == "CHALLENGE"


async def test_only_tiktoks_own_requests_are_repeated(page):
    client = await opened(page)
    kept = dict(client._templates)
    assert sorted(kept) == [0, 1, 3]
    for url, body in (("https://im-api.tiktok.com.example.org/v2/message/get_by_user_init", None), ("http://im-api-sg.tiktok.com/v2/message/get_by_user_init", None),
                      ("https://im-api-sg.tiktok.com/v1/message/send", None), ("https://im-api-sg.tiktok.com/v2/message/get_by_user_init", b"<html>")):
        client._watch(Request(0, url, body))
    assert client._templates == kept
    client._watch(Request(0, "https://im-api-va.tiktok.com/v2/message/get_by_user_init"))
    assert client._templates[0][0] == "https://im-api-va.tiktok.com/v2/message/get_by_user_init"


async def test_an_account_without_groups(page):
    page.inboxes = (0, 3)
    client = await opened(page)
    assert {c["folder"] for c in await client.conversations(100)} == {"inbox", "requests"}
    assert {kind for command, kind in page.mailbox.asked if command == wire.LIST} == {0, 3}


@pytest.mark.parametrize("size", [1, 7, 20, 25, 100])
async def test_messages_page_back_without_gaps_or_repeats(page, size):
    client = await opened(page)
    seen, before = [], None
    while batch := await client.messages(BUSY, size, before):
        assert len(batch) <= size
        seen, before = seen + batch, batch[-1]["id"]
    assert [m["text"] for m in seen] == [f"text {n}" for n in reversed(range(60))]
    assert seen[0]["outgoing"] and seen[0]["sender"] == MAX
    assert not seen[1]["outgoing"] and seen[1]["sender"] == LEE
    # Every page of the history is asked for once, plus once more for the end when the place was not kept.
    assert len([command for command, _ in page.mailbox.asked if command == wire.HISTORY]) <= 6


async def test_the_list_and_the_history_name_a_message_the_same_way(page):
    client = await opened(page)
    newest, listed = (await client.messages(BUSY, 1))[0], (await client.conversations(1))[0]["last_message"]
    assert newest["id"] == listed["id"] == "519647.9159" and newest["created_at"] == "1970-01-01T00:08:39.647Z"


async def test_older_messages_without_a_remembered_place(page):
    client = await opened(page)
    assert [m["text"] for m in await client.messages(BUSY, 2, "503330.9110")] == ["text 9", "text 8"]
    # The cursor's message was deleted since: go on with what is older.
    assert (await client.messages(BUSY, 1, "503330.1"))[0]["text"] == "text 9"
    assert await code(client.messages(BUSY, 2, "x")) == "INVALID_ARGUMENTS"


async def test_a_page_of_hidden_messages_does_not_end_the_history(page):
    notices = [raw_message(500 + n, 600_000 + n, kind=1) for n in range(25)]
    old = raw_message(1, 1000, text="the first")
    page.mailbox.chats[BUSY] = raw_chat(BUSY, [*notices, old])
    client = await opened(page)
    assert [m["text"] for m in await client.messages(BUSY)] == ["the first"]


async def test_a_cursor_that_does_not_move_ends_the_history(page):
    client = await opened(page)
    page.mailbox.read = lambda *_: (200, answer(wire.HISTORY, history={"messages": [raw_message(1, 1000)], "next_cursor": 1_000_000, "has_more": 1}))
    client._infos[BUSY] = (0, wire.empty(wire.CONVERSATION) | {"id": BUSY})
    assert len(await client.messages(BUSY)) == 1


async def test_overlapping_pages_do_not_repeat_a_message(page):
    letters = [raw_message(n, 1000 * n, text=f"text {n}") for n in range(1, 31)]
    page.mailbox.chats[BUSY] = raw_chat(BUSY, letters)
    client, read = await opened(page), page.mailbox.read

    def overlapping(address, body):
        status, data = read(address, body)
        found = wire.decode(wire.ANSWER, data)
        if found["command"] == wire.HISTORY and len(asked := [c for c, _ in page.mailbox.asked if c == wire.HISTORY]) == 1:
            data = answer(wire.HISTORY, history={"messages": sorted(letters, key=lambda m: -m["index"])[:20], "next_cursor": letters[12]["index"], "has_more": 1})
        return status, data

    page.mailbox.read = overlapping
    assert [m["text"] for m in await client.messages(BUSY, 30)] == [f"text {n}" for n in reversed(range(1, 31))]


async def confirmed(client, text, known, heard=None):
    future = asyncio.get_running_loop().create_future()
    if heard:
        future.set_result(wire.decode(wire.ANSWER, answer(wire.SEND, send=heard)))
    return await client._confirmed(BUSY, text, known, future)


async def test_a_sent_message_is_named_only_by_what_tiktok_keeps(page, monkeypatch):
    monkeypatch.setattr(inbox, "CHECK_EVERY", 0.01)
    client = await opened(page)
    known, _ = await client._history(BUSY)
    # Accepted, but not in the history: a time of this computer's would give the message a second name later.
    with pytest.raises(InboxError) as failure:
        await confirmed(client, "text 59", known, {"id": 9999, "status": 0})
    assert (failure.value.code, failure.value.exit_code) == ("SUBMISSION_UNCERTAIN", 4) and "accepted" in failure.value.message
    # Without TikTok's answer an older message with the same text is not the sent one, even when a deletion brings it back.
    page.mailbox.chats[BUSY]["messages"].pop(0)
    with pytest.raises(InboxError) as failure:
        await confirmed(client, "text 39", known)
    assert failure.value.code == "SUBMISSION_UNCERTAIN" and "accepted" not in failure.value.message
    page.mailbox.post(BUSY, "text 39")
    page.mailbox.chats[BUSY]["messages"][0]["create_time"] = 600_000
    assert (await confirmed(client, "text 39", known))["id"] == "600000.9999" == (await client.messages(BUSY, 1))[0]["id"]


@pytest.mark.parametrize("status,refusal,expected", [
    (429, 0, "RATE_LIMITED"), (500, 0, "TIKTOK_ERROR"), (200, 1, "SIGNED_OUT"), (200, 200005, "SIGNED_OUT"), (200, 18, "RATE_LIMITED"), (200, 3, "CONVERSATION_NOT_FOUND"),
    (200, 77, "TIKTOK_ERROR")])
async def test_refusals_are_named(page, status, refusal, expected):
    client = await opened(page)
    page.mailbox.status, page.mailbox.refusal = status, refusal
    assert await code(client.conversations()) == expected
    assert await code(opened(page)) == expected  # an account is not open while its conversations do not answer


async def test_a_changed_answer(page):
    client = await opened(page)
    for changed in (b"<html>private</html>", b"", answer(wire.SEND)):
        page.mailbox.read = lambda *_: (200, changed)
        assert await code(client.conversations()) == "PAGE_CHANGED"


@pytest.mark.parametrize("value", ["", "../inbox", "0:1:100:200/", "1 or 2 or 3", "55555&tab=1", None])
async def test_a_conversation_id_cannot_change_the_request(page, value):
    client = await opened(page)
    assert await code(client.messages(value)) == "INVALID_CONVERSATION"
    assert await code(client.send(value, "x", None)) == "INVALID_CONVERSATION"


async def test_conversations_nobody_can_open(page):
    client = await opened(page)
    assert await code(client.messages(chat(77777))) == "CONVERSATION_NOT_FOUND"
    assert await code(client.send(chat(BOB), "x", None)) == "CANNOT_REPLY"  # a request waits for the owner
    page.mailbox.chats[chat(BOB)]["info"]["core"]["ext"] = {}
    client._post = client._composer = lambda *_: asyncio.sleep(0)
    page.mailbox.chats[BUSY]["info"]["is_participant"] = 0
    assert BUSY not in [c["id"] for c in await client.conversations(100)]


async def test_text_is_measured_the_way_the_page_does(page):
    client = await opened(page)
    assert await code(client.send(BUSY, "\U0001f334" * 3001, None)) == "INVALID_TEXT"


async def test_the_list_is_asked_for_when_there_is_news(page, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(inbox.time, "monotonic", lambda: now[0])
    client = TikTok(Context(page), timeout=5)
    await client.open()
    before, asked = await client.shown(), len(page.mailbox.asked)
    page.mailbox.chats[BUSY]["messages"].insert(0, raw_message(500, 700_000, text="news"))
    assert await client.shown() == before and len(page.mailbox.asked) == asked
    for quiet in (wire.field(13, 1), frame(answer(wire.LIST)), "text"):
        page.socket.tell(quiet)
        assert await client.shown() == before and len(page.mailbox.asked) == asked
    page.socket.tell(frame(answer(500)))
    first = await client.shown()
    assert first != before and len(page.mailbox.asked) == asked + 3
    # The list can lag behind the news, so it is asked for once more, and then once a minute.
    now[0] += inbox.SOON
    await client.shown()
    assert len(page.mailbox.asked) == asked + 6
    now[0] += inbox.SOON
    await client.shown()
    assert len(page.mailbox.asked) == asked + 6
    now[0] += inbox.LOOK_EVERY
    assert await client.shown() == first and len(page.mailbox.asked) == asked + 9
    page.url = HOME + "login"
    assert await code(client.shown()) == "SIGNED_OUT"


def test_pages_that_need_the_owner():
    for path in ("login", "login/phone-or-email?lang=en", "logout", "signup/"):
        assert blocked(HOME + path).code == "SIGNED_OUT"
    for path in ("", "messages?lang=en", "loginideas", "@login"):
        assert blocked(HOME + path) is None


@pytest.mark.parametrize("raw,expected", [
    ({"kind": 7}, ("hi", [])), ({"kind": 7, "content": {"aweType": 0}}, ("", [("other", None)])), ({"kind": 8, "content": {"itemId": "1", "content_name": "Palm"}}, ("", [("shared", "Palm")])),
    ({"kind": 5, "content": {"url": {}}}, ("", [("image", None)])), ({"kind": 1803, "content": {}}, ("", [("video", None)])), ({"kind": 10_006, "content": {}}, ("", [("audio", None)])),
    ({"kind": 4242, "content": ["another form"]}, ("", [("other", None)]))])
def test_what_a_message_carries(raw, expected):
    found = parse.message(raw_message(1, 1000, **raw), ME, {})
    assert (found["text"], [(a["kind"], a["name"]) for a in found["attachments"]]) == expected


def test_a_deleted_message_shows_nothing():
    found = parse.message(raw_message(1, 1500, text="secret", is_recalled="true"), ME, {})
    assert (found["deleted"], found["text"], found["attachments"]) == (True, "", [])


def test_messages_the_page_hides():
    shown = [raw_message(1, 1000), raw_message(2, 1000, visible=f"{ANN},{ME}"), raw_message(3, 1000, invisible=ANN)]
    hidden = [raw_message(4, 1000, visible=ANN), raw_message(5, 1000, invisible=f"{ANN},{ME}"), raw_message(6, 1000, kind=50_001), raw_message(7, 1000, kind=1),
              raw_message(8, 1000) | {"status": 1}]
    assert [m["id"] for m in parse.messages(hidden + shown, ME, {})] == ["1000.9003", "1000.9002", "1000.9001"]


def test_groups_names_and_empty_conversations():
    def shape(**extra):
        key = extra.pop("key", BUSY)
        return parse.conversation(raw_chat(key, [], **extra)["info"], [], ME, {ANN: LEE})

    unnamed = shape(key="7300000000000000001", inbox=1, kind=2, members=(ME, ANN, BOB))
    assert (unnamed["group"], unnamed["title"], unnamed["last_message"], unnamed["updated_at"]) == (True, "Ann Lee, TikTok", None, None)
    assert shape(kind=18)["group"]  # a group of some business kind
    assert [p["id"] for p in shape(members=())["participants"]] == [ANN]  # the id names both sides
    assert shape(members=(ME,))["title"] == "TikTok"
    assert parse.unread(raw_chat(BUSY, [], unread=-3)["info"]) == 0
    assert parse.iso(0) is None and parse.iso(1798081200000) == "2026-12-24T03:00:00.000Z"


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "LOOK_EVERY", 0.01)
    monkeypatch.setattr(inbox, "LOOK_EVERY", 0)
    page = Page(Mailbox(raw_chat(BUSY, [raw_message(1, 1000)])))

    @asynccontextmanager
    async def session(profile, headless=True):
        yield Context(page)

    service = Service(NETWORK, State(tmp_path / "state"), session)
    async with TestClient(TestServer(application(service, TOKEN)), headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        client.page = page
        yield client


async def ready(api):
    async with asyncio.timeout(5):
        while True:
            accounts = (await (await api.get("/accounts")).json())["accounts"]
            if accounts and accounts[0]["status"] not in {"signing_in", "starting"}:
                return accounts[0]
            await asyncio.sleep(0.01)


async def test_the_service_signs_in_reads_and_reports_new_messages(api):
    assert (await (await api.post("/accounts")).json())["account"] == "tiktok-1"
    assert await ready(api) == {"account": "tiktok-1", "name": "Max Owner", "handle": "max", "status": "ready", "error": None}
    path = "/accounts/tiktok-1/conversations"
    assert (await (await api.get(path)).json())["conversations"][0]["id"] == BUSY
    assert len((await (await api.get(f"{path}/{BUSY.replace(':', '%3A')}/messages?limit=5")).json())["messages"]) == 1
    cursor = (await (await api.get("/events")).json())["cursor"]
    await asyncio.sleep(0.1)
    api.page.mailbox.chats[BUSY] = raw_chat(BUSY, [raw_message(1, 1000), raw_message(2, 2000, text="one"), raw_message(3, 3000, text="two")])
    texts = []
    async with asyncio.timeout(5):
        while len(texts) < 2:
            news = await (await api.get("/events", params={"after": cursor, "wait": 5})).json()
            texts, cursor = texts + [e["message"]["text"] for e in news["events"]], news["cursor"]
    assert texts == ["one", "two"]
    api.page.url = HOME + "login"
    async with asyncio.timeout(5):
        while (await ready(api))["status"] == "ready":
            await asyncio.sleep(0.01)
    assert (await ready(api))["status"] == "signed_out"


def test_the_command_and_its_settings(capsys, tmp_path, monkeypatch):
    assert main(["--state-dir", str(tmp_path / "state"), "accounts"]) == 0
    assert json.loads(capsys.readouterr().out) == {"platform": "tiktok", "schema": 1, "status": "ok", "error": None, "accounts": []}
    assert main(["--version"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == NETWORK.version != "0"
    monkeypatch.setenv("TIKTOK_AUTOMATION_STATE_DIR", str(tmp_path))
    assert (NETWORK.state_root(), NETWORK.setting("TOKEN"), NETWORK.max_text) == (tmp_path, "TIKTOK_AUTOMATION_TOKEN", 6000)
