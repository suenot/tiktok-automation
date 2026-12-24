"""Direct messages of one signed-in account, through TikTok's own web page.

The page asks TikTok for its conversations in protobuf. This client learns those requests, repeats them from inside the page to read,
and listens to the page's WebSocket to hear about news. A message goes through the page's own composer, in a tab of its own.
"""

import asyncio
from base64 import b64decode, b64encode
from collections.abc import AsyncIterator, Callable
from functools import partial
from itertools import count
import json
import re
import time
from urllib.parse import urlencode, urlparse

from inbox_automation import Client, InboxError, Network, before_time, page_size
from inbox_automation.browser import one
from inbox_automation.cli import main as run
from inbox_automation.client import PAGE, message_time
from playwright.async_api import Error as PageError

from . import human, inbox_parse as parse, wire

HOME = "https://www.tiktok.com/"
INBOX = HOME + "messages?lang=en"
PROFILES = HOME + "tiktok/v1/im/user/profile/?"
WEB_APP = 1988                     # how TikTok's web page names itself
PROFILES_AT_ONCE = 99
HOST = re.compile(r"([a-z0-9-]+\.)*tiktok[vw]?\.(com|us|eu)")
LIST_PATH = re.compile(r"/v\d+/message/get_by_user_init/?")
HISTORY_PATH = "/v1/message/get_by_conversation"
SEND_PATH = re.compile(r"/v\d+/message/send/?")
SIGNED_OUT = re.compile(r"^/(login|signup|logout)(/|$)")
CAPTCHA = '[id^="captcha"], [class*="captcha"]'
CONVERSATION_ID = re.compile(r"[0-9A-Za-z:_-]{5,120}")

EXPIRED, MISSING, TOO_FAST = {1, 100, 200005}, {3, 15, 100017}, 18  # TikTok's own error numbers
LOOK_EVERY = 60                    # seconds between two requests for the list while the WebSocket is silent
SOON = 5                           # seconds until the second look after news: the list can lag behind the WebSocket
OTHER_INBOXES = 3                  # seconds the page gets to ask for its groups and requests after its friends
LIST_STILL = 10                    # seconds without a new row after which the page's list is complete
CHECK_EVERY = 3                    # seconds between two looks for the sent message
ANSWER_WITHIN = 20                 # seconds for one whole answer
MAX_TEXT = 6000
TRIES = 2                          # typing one message; nothing is sent before the field holds exactly the text
KEPT = 50                          # conversations whose place in the history is remembered

FETCH = """async ([url, method, headers, body, limit]) => {
  const answer = await fetch(url, {method, headers, credentials: 'include', signal: AbortSignal.timeout(limit), body: body === null ? undefined : Uint8Array.from(atob(body), c => c.charCodeAt(0))});
  const blob = await answer.blob();
  const data = await new Promise((done, failed) => {
    const reader = new FileReader();
    reader.onload = () => done(String(reader.result));
    reader.onerror = () => failed(new Error('unreadable answer'));
    reader.readAsDataURL(blob);
  });
  return [answer.status, data.slice(data.indexOf(',') + 1)];
}"""
PROTOBUF = {"accept": "application/x-protobuf", "content-type": "application/x-protobuf"}
# null: the page has another form. An empty object: nobody is signed in.
VIEWER = """() => {
  try {
    const app = JSON.parse(document.getElementById('__UNIVERSAL_DATA_FOR_REHYDRATION__').textContent)['__DEFAULT_SCOPE__']['webapp.app-context'];
    const user = app.user || {};
    return user.uid ? {id: String(user.uid), handle: user.uniqueId, name: user.nickName} : {};
  } catch { return null; }
}"""
ROW = '[data-e2e="dm-new-conversation-item"]'
# Conversation id and whether it is the open one. TikTok ships two forms of its list; the older one keeps both only in React.
ROWS = """rows => rows.map(row => {
  const id = row.getAttribute('data-conv-id');
  if (id) return [id, row.getAttribute('aria-selected') === 'true'];
  const element = row.wrappedJSObject || row;
  let fiber = null, selected = null;
  for (const key of Object.keys(element)) if (String(key).startsWith('__reactFiber$')) fiber = element[key];
  for (let step = 0; fiber && step < 12; step++, fiber = fiber.return) {
    const props = fiber.memoizedProps;
    if (!props || typeof props !== 'object') continue;
    if (selected === null && typeof props.isSelected === 'boolean') selected = Boolean(props.isSelected);
    if (typeof props.id === 'string' && 'shortId' in props) return [String(props.id), selected === true];
  }
  return ['', false];
})"""
EDITOR = '[data-e2e="dm-new-input-editor"] [contenteditable="true"]'
WRITTEN = "field => [...field.querySelectorAll('[data-block]')].map(line => line.textContent).join('\\n')"
SEND = '[data-e2e="dm-new-send-btn"]'


def blocked(url: str) -> InboxError | None:
    if SIGNED_OUT.search(urlparse(url).path or "/"):
        return InboxError("SIGNED_OUT", "TikTok ended this session; run login again.")
    return None


def conversation_id(value: str) -> str:
    if not isinstance(value, str) or not CONVERSATION_ID.fullmatch(value):
        raise InboxError("INVALID_CONVERSATION", "Take the conversation id from the conversations list.")
    return value


def refused(status: int, code: int = 3) -> InboxError | None:
    """TikTok's own words stay out of the errors: they can be private."""
    if status in EXPIRED:
        return InboxError("SIGNED_OUT", "TikTok ended this session; run login again.")
    if status in MISSING:
        return InboxError("CONVERSATION_NOT_FOUND", "TikTok knows no such conversation in this account.", 3)
    if status == TOO_FAST:
        return InboxError("RATE_LIMITED", "TikTok asks to slow down; try again later.", code)
    return InboxError("TIKTOK_ERROR", f"TikTok answered with error {status}.", code) if status else None


def answered(status: int, data: bytes, command: int) -> dict:
    """The part of an answer that belongs to this command."""
    if status == 429:
        raise refused(TOO_FAST)
    if status != 200:
        raise InboxError("TIKTOK_ERROR", f"TikTok answered with status {status}.", 3)
    try:
        answer = wire.decode(wire.ANSWER, data)
    except ValueError:
        answer = None
    if answer and answer["status"]:
        raise refused(answer["status"])
    if not answer or answer["command"] != command:
        raise InboxError("PAGE_CHANGED", "TikTok changed its message answers; update tiktok-automation.", 3)
    return answer["body"][{wire.LIST: "list", wire.HISTORY: "history"}[command]]


async def why(page, otherwise: InboxError) -> InboxError:
    """What stopped the page, when it says so."""
    if blocked(page.url):
        return blocked(page.url)
    shown = page.locator(CAPTCHA)
    for place in range(await shown.count()):
        if await shown.nth(place).is_visible():
            return InboxError("CHALLENGE", "TikTok asks for a verification; run login again and pass it in the window.")
    return otherwise


class TikTok(Client):
    # Asking for messages leaves them unread: the page reports what was read in a request of its own.
    reading_marks_read = False

    def __init__(self, context, timeout=45):
        self.context, self.timeout = context, timeout
        self.page, self.me, self.handle, self.name = None, None, "", ""
        self._templates, self._sequence = {}, count(50_001)
        self._digest, self._look_at, self._news = "", 0.0, False
        self._infos, self._people, self._older = {}, {}, {}

    async def open(self):
        """Open the messages page and learn who is signed in and how the page asks for its conversations."""
        self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
        self.page.on("request", self._watch)
        self.page.on("websocket", lambda socket: socket.on("framereceived", self._hear))
        await self.page.goto(INBOX, wait_until="domcontentloaded", timeout=self.timeout * 1000)
        self._stopped_at(self.page)
        user = await self.page.evaluate(VIEWER)
        if user is None:
            raise await why(self.page, InboxError("PAGE_CHANGED", "TikTok did not say who is signed in.", 3))
        if not user:
            raise InboxError("SIGNED_OUT", "Nobody is signed in to TikTok; run login again.")
        who = parse.person(user["id"], user.get("handle"), user.get("name"))
        self.me, self.handle, self.name = who["id"], who["handle"], who["name"]
        self._people[self.me] = who
        await self._learned()
        await self._look()  # an account is open when its conversations answer
        return self

    @staticmethod
    def _stopped_at(page):
        if blocked(page.url):
            raise blocked(page.url)

    def _watch(self, request):
        """Keep the page's newest request for each of its inboxes: it carries everything TikTok wants to see in one."""
        address = urlparse(request.url)
        if request.method != "POST" or not LIST_PATH.fullmatch(address.path) or address.scheme != "https" or not HOST.fullmatch(address.netloc):
            return
        body = request.post_data_buffer or b""
        try:
            asked = wire.decode(wire.REQUEST, body)
        except ValueError:
            return
        if asked["command"] == wire.LIST:
            self._templates[asked["inbox_type"]] = (request.url, body)

    def _hear(self, frame):
        answer = wire.framed(wire.ANSWER, frame)
        if answer and answer["command"] in wire.NEWS:
            self._look_at, self._news = 0.0, True

    async def _learned(self):
        deadline = time.monotonic() + self.timeout
        while parse.FRIENDS not in self._templates:
            self._stopped_at(self.page)
            if time.monotonic() > deadline:
                raise await why(self.page, InboxError("PAGE_CHANGED", "TikTok's page asked for no conversations: this account has no direct messages, "
                                                                      "or the page has changed.", 3))
            await self.page.wait_for_timeout(200)
        deadline = time.monotonic() + OTHER_INBOXES
        while time.monotonic() < deadline and not {parse.GROUPS, parse.REQUESTS} <= self._templates.keys():
            await self.page.wait_for_timeout(200)

    async def _ask(self, inbox: int, command: int, request: Callable[[bytes, int], bytes]) -> dict:
        """One of the page's own reading requests, asking for something else."""
        address, template = self._templates[inbox]
        if command == wire.HISTORY:
            address = f"https://{urlparse(address).netloc}{HISTORY_PATH}"
        body = b64encode(request(template, next(self._sequence))).decode()
        status, data = await self.page.evaluate(FETCH, [address, "POST", PROTOBUF, body, ANSWER_WITHIN * 1000])
        return answered(status, b64decode(data), command)

    async def _list(self, inbox: int, cursor=0) -> dict:
        answer = await self._ask(inbox, wire.LIST, lambda template, sequence: wire.list_request(template, sequence, inbox, cursor))
        self._infos.update((info["id"], (inbox, info)) for info in answer["conversations"])
        return answer

    async def _lists(self, inbox: int) -> AsyncIterator[dict]:
        """One inbox, page by page."""
        cursor, seen = 0, set()
        while True:
            answer = await self._list(inbox, cursor)
            yield answer
            new, following = {info["id"] for info in answer["conversations"]} - seen, answer["next_cursor"]
            if not answer["has_more"] or not new or following in (0, cursor):
                return
            seen, cursor = seen | new, following

    async def _look(self):
        self._look_at, self._news = time.monotonic() + (SOON if self._news else LOOK_EVERY), False
        self._digest = parse.digest([await self._list(inbox) for inbox in sorted(self._templates)])

    async def shown(self) -> str:
        """The newest state of the list. It is asked for when the page's WebSocket brings news, and once a minute without any."""
        self._stopped_at(self.page)
        if time.monotonic() >= self._look_at:
            await self._look()
        return self._digest

    async def _meet(self, keys):
        """Learn the names of these people. A name is not worth losing a message: without an answer the next call asks again."""
        missing = [key for key in dict.fromkeys(keys) if key not in self._people and key.isdigit() and key != "0"]
        for start in range(0, len(missing), PROFILES_AT_ONCE):
            asked = json.dumps(missing[start:start + PROFILES_AT_ONCE], separators=(",", ":"))
            try:
                status, data = await self.page.evaluate(FETCH, [PROFILES + urlencode({"aid": WEB_APP, "user_ids": asked}), "GET", {}, None, ANSWER_WITHIN * 1000])
                found = parse.profiles(json.loads(b64decode(data))) if status == 200 else []
            except (PageError, ValueError):
                return
            self._people.update((person["id"], person) for person in found)

    async def conversations(self, limit=PAGE) -> list[dict]:
        limit, found = page_size(limit), {}
        for inbox in sorted(self._templates):
            infos, letters = {}, {}
            async for answer in self._lists(inbox):
                infos.update((info["id"], info) for info in answer["conversations"] if parse.listed(info, self.me))
                for raw in parse.unpacked(answer):
                    letters.setdefault(raw["conversation_id"], {})[raw["id"]] = raw
                if len(infos) >= limit:
                    break
            await self._meet(key for info in infos.values() for key in parse.others(info, self.me))
            await self._meet(str(raw["sender"]) for key in infos for raw in letters.get(key, {}).values())
            for key, info in infos.items():
                found.setdefault(key, parse.conversation(info, list(letters.get(key, {}).values()), self.me, self._people))
        return sorted(found.values(), key=lambda c: c["updated_at"] or "", reverse=True)[:limit]

    async def _info(self, conversation: str) -> tuple[int, dict]:
        """The inbox of a conversation and what TikTok's list says about it."""
        if conversation_id(conversation) not in self._infos:
            for inbox in sorted(self._templates):
                async for _ in self._lists(inbox):
                    if conversation in self._infos:
                        return self._infos[conversation]
            raise InboxError("CONVERSATION_NOT_FOUND", "TikTok knows no such conversation in this account.", 3)
        return self._infos[conversation]

    async def _history(self, conversation: str, anchor=wire.NEWEST) -> tuple[list[dict], int | None]:
        inbox, info = await self._info(conversation)
        answer = await self._ask(inbox, wire.HISTORY, lambda template, sequence: wire.history_request(
            template, sequence, parse.inbox_type(info), info, anchor))
        raws, following = parse.unpacked(answer), answer["next_cursor"]
        await self._meet(str(raw["sender"]) for raw in raws)
        return parse.messages(raws, self.me, self._people), following if answer["has_more"] and 0 < following < anchor else None

    async def messages(self, conversation: str, limit=PAGE, before: str | None = None) -> list[dict]:
        """Newest first. TikTok pages by places of its own, so the place where the last page ended is remembered."""
        size, moment = page_size(limit), before_time(before)
        kept = self._older.pop(conversation_id(conversation), None)
        going_on = before is not None and kept is not None and kept[0] == before
        rest, anchor = kept[1:] if going_on else await self._history(conversation)
        found, seen, passed = [], set(), going_on or before is None
        while True:
            for place, item in enumerate(rest):
                if item["id"] in seen:
                    continue  # the pages overlap
                if not passed:
                    # The cursor itself, or the first message older than one that has been deleted since.
                    passed = item["id"] == before or message_time(item) < moment
                    if item["id"] == before or not passed:
                        continue
                found.append(item)
                seen.add(item["id"])
                if len(found) == size:
                    self._older[conversation] = (item["id"], rest[place + 1:], anchor)
                    if len(self._older) > KEPT:
                        self._older.pop(next(iter(self._older)))
                    return found
            if anchor is None:
                return found
            rest, anchor = await self._history(conversation, anchor)

    async def send(self, conversation: str, text: str, before_send) -> dict | None:
        """Enter the text and click Send once. Without before_send everything but the click is checked."""
        conversation_id(conversation)
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if len(text.encode("utf-16-le", "surrogatepass")) > 2 * MAX_TEXT:
            raise InboxError("INVALID_TEXT", f"TikTok takes {MAX_TEXT} characters in a message and counts most emoji as two.")
        self._infos.pop(conversation, None)  # the owner may have accepted the request since the last look
        _, info = await self._info(conversation)
        if parse.requested(info, self.me):
            raise InboxError("CANNOT_REPLY", "Accept this message request on TikTok before answering it.", 3)
        known, _ = await self._history(conversation)
        # The page marks a conversation as read as soon as it is open, so it gets a tab that is closed right after.
        page, heard = await self.context.new_page(), asyncio.get_running_loop().create_future()
        try:
            self._listen(page, heard)
            editor = await self._composer(page, conversation)
            try:
                if not await self._post(page, editor, conversation, text, before_send):
                    return None
                return await self._confirmed(conversation, text, known, heard)
            finally:
                await self._clear(editor)
        finally:
            await page.close()

    @staticmethod
    def _listen(page, heard):
        """TikTok's answer to the one message this tab sends comes over the WebSocket, or over HTTP when there is none."""
        def answer(found):
            if found and found["command"] == wire.SEND and not heard.done():
                heard.set_result(found)

        async def fetched(response):
            if SEND_PATH.fullmatch(urlparse(response.url).path):
                try:
                    answer(wire.decode(wire.ANSWER, await response.body()))
                except (PageError, ValueError):
                    pass  # the message itself is looked for as well

        page.on("websocket", lambda socket: socket.on("framereceived", lambda frame: answer(wire.framed(wire.ANSWER, frame))))
        page.on("response", fetched)

    @staticmethod
    async def _rows(page) -> list:
        """Each row of the list with the conversation it holds and whether that one is open."""
        rows = await page.query_selector_all(ROW)
        return [(row, *about) for row, about in zip(rows, await page.evaluate(ROWS, rows))]

    async def _composer(self, page, conversation):
        """The message field of exactly this conversation."""
        await page.goto(INBOX, wait_until="domcontentloaded", timeout=self.timeout * 1000)
        self._stopped_at(page)
        started, rows, changed = time.monotonic(), [], time.monotonic()
        while not (row := next((row for row, key, _ in rows if key == conversation), None)):
            now = time.monotonic()
            if now - (changed if rows else started) > (LIST_STILL if rows else self.timeout):
                if rows and not any(key for _, key, _ in rows):
                    raise InboxError("UI_CHANGED", "TikTok's page no longer says which conversation is which; update tiktok-automation.", 3)
                raise await why(page, InboxError("CONVERSATION_NOT_FOUND", "TikTok's page does not show this conversation in its list.", 3))
            await page.wait_for_timeout(300)
            found = await self._rows(page)
            if len(found) != len(rows):
                changed = time.monotonic()
            rows = found
        await self._uncovered(row, "the conversation")  # the element itself, not its place: a new message moves the rows
        await row.click(timeout=self.timeout * 1000)  # Camoufox itself draws the way of the hand to it
        await human.settle(page)
        await self._selected(page, conversation)
        editor = page.locator(EDITOR)
        try:
            await editor.first.wait_for(state="visible", timeout=self.timeout * 1000)
        except PageError:
            raise await why(page, InboxError("CANNOT_REPLY", "This conversation has no message field.", 3)) from None
        await one(editor, "the message field")
        if (await editor.evaluate(WRITTEN)).strip():
            raise InboxError("DRAFT_PRESENT", "This conversation holds an unsent draft; send or delete it on TikTok first.", 3)
        return editor

    async def _selected(self, page, conversation):
        if [key for _, key, selected in await self._rows(page) if selected] != [conversation]:
            raise InboxError("UI_CHANGED", "TikTok's page opened another conversation, so nothing was sent.", 3)

    async def _post(self, page, editor, conversation, text, before_send) -> bool:
        """Whether Send was clicked."""
        await self._uncovered(editor, "the message field")
        for _ in range(TRIES):
            await editor.click(timeout=self.timeout * 1000)
            await human.settle(page)
            await human.type_message(page, text)
            await page.wait_for_timeout(500)
            if await editor.evaluate(WRITTEN) == text:
                break
            # A panel that is still being built can take the focus away from the field. Nothing was sent, so type it again.
            await self._clear(editor)
        else:
            raise InboxError("TEXT_MISMATCH", "The message field does not hold the requested text.", 3)
        button = await one(page.locator(SEND), "the Send button")
        await self._uncovered(button, "the Send button")
        await self._selected(page, conversation)
        if before_send is None:
            return False
        before_send()
        await button.click()
        return True

    async def _confirmed(self, conversation, text, known, heard) -> dict:
        """The sent message as TikTok keeps it. After the click nothing is known to be unsent, so every failure here is an uncertain one."""
        deadline, ids, newest = time.monotonic() + self.timeout, {item["id"] for item in known}, max(map(message_time, known), default=0)

        def new(item):  # a message deleted meanwhile brings an old one back into the newest page
            return item["outgoing"] and item["id"] not in ids and message_time(item) >= newest and item["text"] == text

        while time.monotonic() < deadline:
            await asyncio.wait({heard}, timeout=CHECK_EVERY)
            sent = None
            if heard.done():
                sent = heard.result()["body"]["send"]
                if heard.result()["status"] or sent["status"]:
                    raise InboxError("SEND_REJECTED", f"TikTok rejected the message with error {heard.result()['status'] or sent['status']}. "
                                                      "Look at the conversation.", 4)
            try:
                found, _ = await self._history(conversation)
            except (InboxError, PageError):
                found = []
            for item in found:
                if item["id"].endswith(f".{sent['id']}") if sent and sent["id"] else new(item):
                    return {"id": item["id"], "created_at": item["created_at"]}
            if sent:
                await asyncio.sleep(1)  # accepted, but the history lags
        raise InboxError("SUBMISSION_UNCERTAIN", "TikTok accepted the message, but does not show it in the conversation yet; look there before another request."
                         if heard.done() else "TikTok did not confirm the send; look at the conversation before another request.", 4)

    @staticmethod
    async def _uncovered(control, description):
        try:
            await control.click(trial=True, timeout=10_000)
        except PageError:
            raise InboxError("UI_CHANGED", f"Something covers {description}; run login again and close it in the window.", 3) from None

    @staticmethod
    async def _clear(editor):
        try:
            await editor.press("ControlOrMeta+A", timeout=2000)
            await editor.press("Backspace", timeout=2000)
        except PageError:
            pass


async def signed_in(context) -> bool:
    return any(c["name"] == "sessionid" and c["value"] for c in await context.cookies(HOME))


NETWORK = Network(id="tiktok", title="TikTok", login_url=HOME + "login?lang=en", signed_in=signed_in, client=TikTok, port=8801, max_text=MAX_TEXT)
main = partial(run, NETWORK)
