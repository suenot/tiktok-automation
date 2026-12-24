"""TikTok's chat answers as plain dictionaries. No network and no browser here."""

from datetime import datetime, timezone
import json

from . import wire

FRIENDS, GROUPS, REQUESTS, FAN_GROUPS = 0, 1, 3, 4  # TikTok's inboxes
GROUP_CHAT = 2                                      # the type of a conversation with more than two people
DISABLED = 1                                        # the status of a message that nobody should see
COMMANDS = 50_000                                   # types from here on are instructions to the page, not messages
NOTICES = {0, 1, 1006, 1007, 1031, 1037, 1039, 10008, 49_999}  # TikTok's own lines between the messages
TEXTS = {7, 10_001}
KINDS = {5: "image", 1805: "image", 10_002: "image",      # stickers
         1802: "image", 10_003: "image", 1803: "video", 10_004: "video", 10_005: "file", 10_006: "audio",
         8: "shared", 25: "shared", 40: "shared", 1021: "shared", 1025: "shared", 10_009: "shared"}  # a video, a profile, a comment, a live, a story, a link


def iso(milliseconds: int) -> str | None:
    if not 0 < milliseconds < 10**14:
        return None
    return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def person(key, handle="", name="") -> dict:
    return {"id": str(key), "handle": handle or "", "name": name or handle or "TikTok"}


def profiles(answer) -> list[dict]:
    """People from an answer of the page's profile request."""
    users = answer.get("users") if isinstance(answer, dict) else None
    users = list(users.values()) if isinstance(users, dict) else users
    found = []
    for user in users if isinstance(users, list) else []:
        user = user if isinstance(user, dict) else {}
        user = user["im_user_profile"] if isinstance(user.get("im_user_profile"), dict) else user
        key = user.get("user_id_str") or user.get("user_id")
        if key:
            found.append(person(key, user.get("unique_id"), user.get("nick_name")))
    return found


def content(raw: dict) -> dict:
    try:
        found = json.loads(raw["content"])
    except ValueError:
        found = None
    return found if isinstance(found, dict) else {}


def text_of(raw: dict) -> str:
    text = content(raw).get("text")
    return text if isinstance(text, str) else ""


def unpacked(answer: dict) -> list[dict]:
    """The messages of an answer. TikTok sends them as they are, or each one packed."""
    if answer["messages"]:
        return answer["messages"]
    found = []
    for data in answer["packed"]:
        try:
            found.append(wire.decode(wire.MESSAGE, data))
        except ValueError:
            continue
    return found


def visible(raw: dict, me: str) -> bool:
    """The page's own rule, without its notices."""
    if raw["status"] == DISABLED or raw["type"] >= COMMANDS or raw["type"] in NOTICES:
        return False
    only, hidden = raw["ext"].get("s:visible"), raw["ext"].get("s:invisible")
    return me in only.split(",") if only else me not in (hidden or "").split(",")


def message(raw: dict, me: str, people: dict) -> dict:
    sender, deleted = str(raw["sender"]), bool(raw["ext"].get("s:is_recalled"))
    text, attached = ("" if deleted else text_of(raw)), []
    if not deleted and raw["type"] not in TEXTS:
        name = content(raw).get("content_name")
        attached = [{"kind": KINDS.get(raw["type"], "other"), "name": name if isinstance(name, str) and name else None}]
    elif not deleted and not text:
        attached = [{"kind": "other", "name": None}]
    return {"id": f"{raw['create_time']}.{raw['id']}", "sender": people.get(sender) or person(sender), "outgoing": sender == me, "text": text, "subject": None,
            "created_at": iso(raw["create_time"]), "edited": False, "deleted": deleted, "attachments": attached}


def messages(raws: list, me: str, people: dict) -> list[dict]:
    """Newest first."""
    found = sorted((raw for raw in raws if visible(raw, me)), key=lambda raw: (raw["create_time"], raw["index"], raw["id"]), reverse=True)
    return [message(raw, me, people) for raw in found]


def inbox_type(info: dict) -> int:
    return info["core"]["inbox_type"] or info["inbox_type"]


def requested(info: dict, me: str) -> bool:
    """Whether the conversation waits for the owner to accept a stranger."""
    return inbox_type(info) == REQUESTS and (info["core"]["ext"] | info["setting"]["ext"]).get("stranger") == me


def listed(info: dict, me: str) -> bool:
    """The page leaves out the conversations the owner is no longer in."""
    return bool(info["is_participant"]) or requested(info, me)


def grouped(info: dict) -> bool:
    return info["type"] & 15 == GROUP_CHAT or inbox_type(info) in (GROUPS, FAN_GROUPS)  # the higher bits say what kind of business it is


def others(info: dict, me: str) -> list[str]:
    """Ids of everyone but the signed-in account. The id of a chat of two is made of both of them: 0:1:<one>:<other>."""
    found = [str(p["user_id"]) for p in info["first_page"]["participants"] if p["user_id"]]
    if not found and not grouped(info):
        found = info["id"].split(":")[2:]
    return [key for key in dict.fromkeys(found) if key != me]


def unread(info: dict) -> int:
    return max(0, info["badge_count"] - info["setting"]["read_badge_count"])


def conversation(info: dict, raws: list, me: str, people: dict) -> dict:
    known = messages(raws, me, people)
    last, members = known[0] if known else None, [people.get(key) or person(key) for key in others(info, me)]
    waits = requested(info, me)
    return {"id": info["id"], "title": info["core"]["name"] if grouped(info) and info["core"]["name"] else ", ".join(p["name"] for p in members) or "TikTok",
            "group": grouped(info), "participants": members, "unread": unread(info), "can_reply": not waits, "folder": "requests" if waits else "inbox",
            "updated_at": last["created_at"] if last else None, "last_message": last}


def digest(answers: list[dict]) -> str:
    """What a change of the list looks like: conversations, their messages, what is unread."""
    return json.dumps([[[c["id"], unread(c)] for c in answer["conversations"]] + [[m["id"], bool(m["ext"].get("s:is_recalled"))] for m in unpacked(answer)]
                       for answer in answers])
