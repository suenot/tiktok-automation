"""An invented TikTok mailbox: its answers in the bytes the real page receives, a fake page and a real HTML page that ask for them."""

from base64 import b64decode, b64encode
import gzip
import json
from urllib.parse import parse_qs, urlparse

from tiktok_automation import wire
from tiktok_automation.inbox import FETCH, INBOX, VIEWER
from tiktok_automation.session import CAPTCHA
from tiktok_automation.wire import field

ME, ANN, BOB = "100", "200", "300"
USERS = {ME: ("max", "Max Owner"), ANN: ("ann_lee", "Ann Lee"), BOB: ("bob", "")}
API = "https://im-api-sg.tiktok.com/v2/message/get_by_user_init"
# Field numbers of the page's own requests, written down here once more, so a slip in the package cannot hide in its tests.
ASKED = {1: ("command", int), 2: ("sequence", int), 4: ("token", str), 6: ("inbox_type", int), 8: ("body", {
    203: ("list", {1: ("cursor", int)}),
    301: ("history", {1: ("id", str), 2: ("type", int), 3: ("short_id", int), 4: ("direction", int), 5: ("anchor", int), 6: ("limit", int)})})}


def encode(layout, values) -> bytes:
    numbers, out = {name: (number, kind) for number, (name, kind) in layout.items()}, b""
    for name, value in values.items():
        number, kind = numbers[name]
        if kind is dict:
            out += b"".join(field(number, field(1, key) + field(2, one)) for key, one in value.items())
            continue
        for one in value if isinstance(kind, wire.Many) else [value]:
            of = kind.of if isinstance(kind, wire.Many) else kind
            out += field(number, encode(of, one) if isinstance(of, dict) else one)
    return out


def chat(other):
    return f"0:1:{ME}:{other}"


def raw_message(number, at, by=ANN, text="hi", kind=7, conversation=chat(ANN), content=None, **ext):
    return {"conversation_id": conversation, "id": 9000 + number, "index": at * 1000 + number, "type": kind, "sender": int(by),
            "content": json.dumps({"text": text} if content is None else content), "ext": {f"s:{key}": value for key, value in ext.items()}, "create_time": at, "status": 0}


def raw_chat(key, messages, unread=0, inbox=0, members=(ME, ANN), kind=1, name="", here=1, **ext):
    info = {"id": key, "short_id": 7_000_000 + sum(key.encode()), "type": kind, "first_page": {"participants": [{"user_id": int(one)} for one in members]}, "is_participant": here,
            "inbox_type": inbox, "badge_count": 5 + unread, "core": {"name": name, "inbox_type": inbox, "ext": ext}, "setting": {"ext": {}, "read_badge_count": 5}}
    return {"info": info, "messages": sorted(({**m, "conversation_id": key} for m in messages), key=lambda m: -m["index"])}


def template(inbox, token="page-token"):
    """What the page sends for one inbox: also things this package knows nothing about."""
    return (field(1, 203) + field(2, 10_001) + field(3, "1.6.0") + field(4, token) + field(5, 3) + field(6, inbox) + field(7, "build") + field(8, field(203, field(1, 0)))
            + field(9, "device") + field(11, "web") + field(15, field(1, "header") + field(2, "value")) + field(18, 1))


def answer(command, status=0, **body):
    return encode(wire.ANSWER, {"command": command, "sequence": 1, "status": status, "body": body})


def frame(payload, packed=True):
    """A WebSocket frame around an answer. TikTok compresses what it sends."""
    return field(1, 7) + field(8, gzip.compress(payload) if packed else payload)


class Mailbox:
    """Answers like TikTok: 10 conversations a page with their newest message, 20 messages a page, a cursor for the next one."""

    def __init__(self, *chats):
        self.chats = {one["info"]["id"]: one for one in chats}
        self.status, self.refusal, self.packed = 200, 0, False
        self.asked, self.sent = [], []

    def letters(self, messages):
        return {"packed": [encode(wire.MESSAGE, m) for m in messages]} if self.packed else {"messages": messages}

    def read(self, address: str, body: bytes) -> tuple[int, bytes]:
        path, asked = urlparse(address).path, wire.decode(ASKED, body)
        self.asked.append((asked["command"], asked["inbox_type"]))
        assert asked["token"] == "page-token"
        if self.status != 200 or self.refusal:
            return self.status, answer(asked["command"], self.refusal)
        if asked["command"] == wire.LIST:
            assert path == "/v2/message/get_by_user_init"
            found = sorted((c for c in self.chats.values() if c["info"]["inbox_type"] == asked["inbox_type"]), key=lambda c: -max([m["index"] for m in c["messages"]] or [0]))
            start = asked["body"]["list"]["cursor"]
            page = found[start:start + 10]
            return 200, answer(wire.LIST, list={"conversations": [c["info"] for c in page], **self.letters([m for c in page for m in c["messages"][:1]]),
                                                "next_cursor": start + 10, "has_more": int(len(found) > start + 10)})
        assert (asked["command"], path) == (wire.HISTORY, "/v1/message/get_by_conversation")
        about = asked["body"]["history"]
        one = self.chats.get(about["id"])
        if not one:
            return 200, answer(wire.HISTORY, 3)
        assert (about["type"], about["short_id"], about["direction"], about["limit"]) == (one["info"]["type"], one["info"]["short_id"], 1, 20)
        older = [m for m in one["messages"] if m["index"] < about["anchor"]]
        return 200, answer(wire.HISTORY, history={**self.letters(older[:20]), "next_cursor": older[:20][-1]["index"] if older else 0, "has_more": int(len(older) > 20)})

    def people(self, address: str) -> dict:
        query = parse_qs(urlparse(address).query)
        assert query["aid"] == ["1988"]
        self.asked.append(("names", len(json.loads(query["user_ids"][0]))))
        return {"status_code": 0, "users": [{"im_user_profile": {"user_id_str": key, "unique_id": USERS[key][0], "nick_name": USERS[key][1]}}
                                            for key in json.loads(query["user_ids"][0]) if key in USERS]}

    def post(self, conversation, text, status=0) -> bytes:
        """The answer to a new message."""
        self.sent.append((conversation, text))
        if not status:
            self.chats[conversation]["messages"].insert(0, raw_message(999, 90_500, ME, text, conversation=conversation))
        return answer(wire.SEND, send={"id": 9999, "status": status, "client_id": "mine"})


class Request:
    method = "POST"

    def __init__(self, inbox=0, url=API + "?a=1", body=None):
        self.url, self.post_data_buffer = url, template(inbox) if body is None else body


class Nothing:
    async def count(self):
        return 0


class Socket:
    def on(self, _, listener):
        self.tell = listener


class Page:
    def __init__(self, mailbox):
        self.mailbox, self.url, self.viewer, self.inboxes = mailbox, INBOX, {"id": ME, "handle": "max", "name": "Max Owner"}, (0, 1, 3)
        self.listeners, self.socket = {}, Socket()

    def on(self, event, listener):
        self.listeners[event] = listener

    async def goto(self, *_, **__):
        self.listeners["websocket"](self.socket)
        for inbox in self.inboxes:
            self.listeners["request"](Request(inbox))

    async def wait_for_timeout(self, _):
        pass

    def locator(self, selector):
        assert selector == CAPTCHA
        return Nothing()

    async def evaluate(self, script, argument=None):
        if script == VIEWER:
            return self.viewer
        assert script == FETCH
        url, method, _, body, limit = argument
        assert limit > 0
        if method == "GET":
            return [200, b64encode(json.dumps(self.mailbox.people(url)).encode()).decode()]
        status, data = self.mailbox.read(url, b64decode(body))
        return [status, b64encode(data).decode()]


class Context:
    def __init__(self, page):
        self.pages, self.signed_in = [page], True

    async def cookies(self, _=None):
        return [{"name": "sessionid", "value": "x" if self.signed_in else ""}]


# The page asks for its conversations, shows them in one of TikTok's two forms, and sends what is in its field over the WebSocket.
HTML = """<!doctype html><title>TikTok</title><meta charset="utf-8">
<style>[data-e2e=dm-new-conversation-item] { height: 24px } [contenteditable] { min-height: 40px; border: 1px solid }</style>
<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">{"__DEFAULT_SCOPE__": {"webapp.app-context": {"user": {"uid": "100", "uniqueId": "max", "nickName": "Max Owner"}}}}</script>
<div id="list"></div><div id="chat"></div>
<script>
const {keys, templates, socket, older} = __SETTINGS__;
const bytes = text => Uint8Array.from(atob(text), c => c.charCodeAt(0));
const list = document.querySelector('#list'), chat = document.querySelector('#chat');
const line = new WebSocket(socket);
line.binaryType = 'arraybuffer';
line.onmessage = () => {};
for (const body of templates) fetch('https://im-api-sg.tiktok.com/v2/message/get_by_user_init', {method: 'POST', credentials: 'include', body: bytes(body), headers: {'content-type': 'application/x-protobuf'}});
let open = null;
const tie = (row, id, index) => {
  if (!older) { row.dataset.convId = id; row.setAttribute('aria-selected', String(open === id)); return; }
  const owner = {memoizedProps: {id, shortId: '7', index, mode: 'list'}, return: null};
  row['__reactFiber$abc'] = {memoizedProps: {children: 'x'}, return: {memoizedProps: {isSelected: open === id}, return: owner}};
};
const draw = () => [...list.children].forEach((row, index) => tie(row, keys[index], index));
const compose = id => {
  if (id.endsWith(':blocked')) { chat.innerHTML = '<div data-e2e="dm-new-blocked-box">You blocked this account</div>'; return; }
  chat.innerHTML = '<div data-e2e="dm-new-input-editor"><div contenteditable="true"></div></div><span id="place"></span>';
  const field = chat.querySelector('[contenteditable]');
  let lines = [id.endsWith(':draft') ? 'unsent' : ''], all = false, lost = !id.endsWith(':busy');
  const show = () => {
    field.replaceChildren(...lines.map(text => { const block = document.createElement('div'); block.dataset.block = 'true'; block.append(text || document.createElement('br')); return block; }));
    getSelection().selectAllChildren(field.lastChild); getSelection().collapseToEnd();
    const full = lines.join('').trim(), place = chat.querySelector('#place');
    if (full && !place.firstChild) { place.innerHTML = '<button data-e2e="dm-new-send-btn">Send</button>'; place.firstChild.onclick = send; }
    if (!full) place.replaceChildren();
  };
  const send = () => {
    const text = lines.join('\\n'), message = JSON.stringify({conversation: id, text});
    lines = [''];
    if (id.endsWith(':http')) fetch('https://im-api-sg.tiktok.com/v1/message/send', {method: 'POST', body: message}); else line.send(message);
    show();
  };
  field.addEventListener('keydown', event => {
    if (event.key === 'Enter') { event.preventDefault(); send(); }
    else if (event.ctrlKey && event.key === 'm') { event.preventDefault(); lines.push(''); show(); }
    else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'a') { event.preventDefault(); all = true; }
    else if (event.key === 'Backspace') { event.preventDefault(); if (all) lines = ['']; all = false; show(); }
  });
  field.addEventListener('beforeinput', event => {
    event.preventDefault();
    if (id.endsWith(':deaf') && lines[0].length === 2) return;
    lines[lines.length - 1] += event.data || ''; show();
    if (!lost && lines[0].length === 3) { lost = true; field.blur(); }
  });
  field.addEventListener('input', show);  // the browser inserts composed characters itself, whatever beforeinput says
  if (lines[0]) show();
  if (id.endsWith(':covered')) chat.insertAdjacentHTML('beforeend', '<div style="position:fixed;inset:0;background:#fff">Cookies?</div>');
};
setTimeout(() => {
  keys.forEach(id => {
    const row = document.createElement('div');
    row.dataset.e2e = 'dm-new-conversation-item'; row.textContent = 'Somebody';
    row.onclick = () => { open = id.endsWith(':wrong') ? keys[0] : id; draw(); setTimeout(() => compose(open), 100); };
    list.append(row);
  });
  draw();
}, 300);
</script>"""


def html(keys, socket, older):
    settings = {"keys": keys, "templates": [b64encode(template(inbox)).decode() for inbox in (0, 1, 3)], "socket": socket, "older": older}
    return HTML.replace("__SETTINGS__", json.dumps(settings))
