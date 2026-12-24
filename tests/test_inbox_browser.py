"""The page requests, the WebSocket and the composer in the real browser, against an invented page. Nothing leaves this computer.

Run with TIKTOK_AUTOMATION_BROWSER_TESTS=1.
"""

import asyncio
import json
import os

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer
from playwright.async_api import Error as PageError
import pytest

from inbox_automation import InboxError
from inbox_automation.browser import browser_session

from direct_page import ANN, ME, Mailbox, answer, chat, frame, html, raw_chat, raw_message
from tiktok_automation import inbox
from tiktok_automation.inbox import TikTok

pytestmark = pytest.mark.skipif(not os.environ.get("TIKTOK_AUTOMATION_BROWSER_TESTS"), reason="needs the browser")
FIRST, SECOND = chat(ANN), chat("400")
NAMED = {name: f"{chat(500 + place)}:{name}" for place, name in enumerate(
    ("busy", "draft", "blocked", "covered", "wrong", "deaf", "http", "silent", "rejected", "hidden"))}  # what the invented page does with these conversations
TEXT = "Привет, Ann\n\nsecond line \U0001f334"


@pytest.mark.parametrize("older", [False, True])
async def test_read_and_send_in_the_real_browser(tmp_path, monkeypatch, older):
    keys = [SECOND, FIRST, *NAMED.values()]
    mailbox = Mailbox(*(raw_chat(key, [raw_message(1, 1900 - place, text="hello")]) for place, key in enumerate(keys)))
    lines = set()

    def sent(message):
        message = json.loads(message)
        status = 7 if message["conversation"] == NAMED["rejected"] else 0
        found = mailbox.post(message["conversation"], message["text"], status)
        if message["conversation"] == NAMED["silent"]:
            mailbox.chats[NAMED["silent"]]["messages"].pop(0)
            return None
        return found

    async def line(request):
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        lines.add(socket)
        async for message in socket:
            if message.type == WSMsgType.TEXT and (found := sent(message.data)):
                await socket.send_bytes(frame(answer(500)))  # the news about a message can come before its answer
                await socket.send_bytes(frame(found))
        lines.discard(socket)
        return socket

    app = web.Application()
    app.router.add_get("/ws/v2", line)

    async def stall(request):
        answer = web.StreamResponse(headers={"access-control-allow-origin": "https://www.tiktok.com", "access-control-allow-credentials": "true", "content-length": "10"})
        await answer.prepare(request)
        await answer.write(b"half")
        await asyncio.sleep(5)
        return answer

    app.router.add_get("/stall", stall)

    async def respond(route):
        request, url = route.request, route.request.url
        if url.endswith("/stall"):
            await route.continue_()  # to the invented server on this computer
        elif "/message/send" in url:
            await route.fulfill(body=sent(request.post_data), headers={"access-control-allow-origin": "https://www.tiktok.com"})
        elif "/message/" in url:
            headers = {"access-control-allow-origin": "https://www.tiktok.com", "access-control-allow-credentials": "true", "access-control-allow-headers": "content-type"}
            status, body = (200, b"") if request.method == "OPTIONS" else mailbox.read(url, request.post_data_buffer)
            await route.fulfill(status=status, body=body, headers=headers)
        elif "/im/user/profile/" in url:
            await route.fulfill(json=mailbox.people(url))
        else:
            await route.fulfill(content_type="text/html", body=html([key for key in keys if key != NAMED["hidden"]], address, older))

    (tmp_path / "profile").mkdir()
    monkeypatch.setattr(inbox, "LIST_STILL", 1)
    monkeypatch.setattr(inbox, "CHECK_EVERY", 0.5)
    async with TestServer(app) as server, browser_session(tmp_path / "profile") as context:
        address = str(server.make_url("/ws/v2")).replace("http", "ws", 1)
        await context.route("**/*", respond)
        client = await TikTok(context, timeout=10).open()
        assert client.handle == "max" and FIRST in await client.shown()
        with pytest.raises(PageError):  # an answer that stops halfway does not hold the page
            await asyncio.wait_for(client.page.evaluate(inbox.FETCH, [str(server.make_url("/stall")), "GET", {}, None, 500]), 4)
        assert [m["text"] for m in await client.messages(FIRST)] == ["hello"]
        # News on the WebSocket makes the next look a real one.
        before = await client.shown()
        mailbox.chats[SECOND]["messages"].insert(0, raw_message(5, 2000, text="news", conversation=SECOND))
        assert await client.shown() == before
        for socket in lines:
            await socket.send_bytes(frame(answer(500)))
        await client.page.wait_for_timeout(500)
        assert await client.shown() != before

        assert await client.send(FIRST, TEXT, None) is None and mailbox.sent == []
        boundary = []
        found = await client.send(FIRST, " " + TEXT.replace("\n", "\r\n") + "\n", lambda: boundary.append(len(mailbox.sent)))
        assert found == {"id": "90500.9999", "created_at": "1970-01-01T00:01:30.500Z"}
        assert boundary == [0] and mailbox.sent == [(FIRST, TEXT)]
        assert await client.send(NAMED["busy"], "typed twice", None) is None  # this page takes the focus away once
        assert (await client.send(NAMED["http"], "no WebSocket", lambda: None))["id"].endswith(".9999")
        client.timeout, asked = 4, len(mailbox.sent)
        for conversation, before_send, expected in ((NAMED["draft"], None, "DRAFT_PRESENT"), (NAMED["blocked"], None, "CANNOT_REPLY"), (chat(99999), None, "CONVERSATION_NOT_FOUND"),
                                                    (NAMED["hidden"], None, "CONVERSATION_NOT_FOUND"), (NAMED["covered"], None, "UI_CHANGED"),
                                                    (NAMED["wrong"], boundary.clear, "UI_CHANGED"), (NAMED["deaf"], boundary.clear, "TEXT_MISMATCH")):
            with pytest.raises(InboxError) as failure:
                await client.send(conversation, "xyz", before_send)
            assert (conversation, failure.value.code, failure.value.exit_code) == (conversation, expected, 3)
        assert boundary == [0] and len(mailbox.sent) == asked
        for name, expected in (("silent", "SUBMISSION_UNCERTAIN"), ("rejected", "SEND_REJECTED")):
            with pytest.raises(InboxError) as failure:
                await client.send(NAMED[name], "x", lambda: None)
            assert (failure.value.code, failure.value.exit_code) == (expected, 4)
        assert len(context.pages) == 1
