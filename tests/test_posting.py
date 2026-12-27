import asyncio
import subprocess
from types import SimpleNamespace

import pytest

from inbox_automation import InboxError, Post
from tiktok_automation import posting
from tiktok_automation.browser import item_ids
from tiktok_automation.inbox import NETWORK


def post(folder, *names, kind=None):
    media = tuple(folder / name for name in names)
    return Post(kind=kind or ("photo" if len(names) == 1 else "carousel"), text="", media=media, audience="public", ai_generated=False, folder=folder)


def refused(what):
    with pytest.raises(InboxError) as caught:
        posting.check(what)
    assert caught.value.exit_code == 2
    return caught.value.code


def test_the_network_offers_posts():
    offered = NETWORK.publishing
    assert [(kind.id, kind.files) for kind in offered.kinds] == [("photo", (1, 1)), ("carousel", (2, 35)), ("video", (1, 1))]
    assert offered.audiences == ("public", "friends", "private") and offered.ai_label and offered.max_text == 4000


def test_a_photo_is_known_by_its_content(tmp_path):
    for name, head in {"one.jpg": b"\xff\xd8\xff\xe0", "two.png": b"\x89PNG\r\n\x1a\n", "three.webp": b"RIFF\x24\x00\x00\x00WEBPVP8 "}.items():
        (tmp_path / name).write_bytes(head + b"invented")
        posting.check(post(tmp_path, name))
    (tmp_path / "text.jpg").write_text("not a photo")
    (tmp_path / "other.jpg").write_bytes(b"GIF89a invented")
    for names in (("text.jpg",), ("other.jpg",), ("one.jpg", "text.jpg")):
        assert refused(post(tmp_path, *names)) == "INVALID_MEDIA"


def test_a_video_has_to_be_readable(tmp_path):
    (tmp_path / "broken.mp4").write_text("not a video")
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=360x640:r=25", "-t", "3", "-pix_fmt", "yuv420p", tmp_path / "good.mp4"], check=True)
        subprocess.run(["ffprobe", "-version"], check=True, stdout=subprocess.DEVNULL)
    except FileNotFoundError:
        pytest.skip("needs ffmpeg")
    posting.check(post(tmp_path, "good.mp4", kind="video"))
    assert refused(post(tmp_path, "broken.mp4", kind="video")) == "INVALID_MEDIA"


def test_only_ids_of_posts_are_taken_from_an_answer():
    assert item_ids({"single_post_resp_list": [{"item_id": "7000000000000000001", "user_id": "7000000000000000009"}]}) == ["7000000000000000001"]
    assert item_ids({"item_id": "0", "data": [{"video_id": 7000000000000000002}]}) == ["7000000000000000002"]
    assert item_ids(None) == []


def test_a_sign_out_after_the_request_does_not_hide_that_the_post_may_exist(tmp_path):
    async def nothing():
        return False

    page = SimpleNamespace(url="https://www.tiktok.com/login", close=nothing)
    studio = SimpleNamespace(page=page, continue_to_post=nothing)

    def outcome(asked):
        with pytest.raises(InboxError) as caught:
            asyncio.run(posting._posted(studio, "someone", post(tmp_path, "one.png"), asked, []))
        return caught.value.code, caught.value.exit_code

    assert outcome(["request"]) == ("POST_UNCONFIRMED", 4)
    assert outcome([])[0] == "SIGNED_OUT"
