"""The upload form of TikTok Studio in the real browser, against an invented page. Nothing leaves this computer.

Run with TIKTOK_AUTOMATION_BROWSER_TESTS=1.
"""

import json
import os
from urllib.parse import urlparse

import pytest

from inbox_automation import InboxError, Post, Refused
from inbox_automation.browser import browser_session

from studio_page import HANDLE, HTML, ME, OWNER, POSTED, posted
from tiktok_automation import posting
from tiktok_automation.browser import CREATE_PATH

pytestmark = pytest.mark.skipif(not os.environ.get("TIKTOK_AUTOMATION_BROWSER_TESTS"), reason="needs the browser")
VIDEO = f"https://www.tiktok.com/@{HANDLE}/video/{POSTED}"
PHOTO = f"https://www.tiktok.com/@{HANDLE}/photo/{POSTED}"


async def test_posts_in_the_real_browser(tmp_path, monkeypatch):
    async def click(page, locator, *_):  # nobody watches this page
        await locator.click()

    monkeypatch.setattr("tiktok_automation.human.click", click)
    monkeypatch.setattr(posting, "START_WITHIN", 3)
    monkeypatch.setattr(posting, "ANSWER_WITHIN", 5)
    monkeypatch.setattr(posting, "PROCESSING", -115)  # a file that is never processed is given up after 5 seconds
    sent, answers, page, clicks = [], [], [HTML], []

    async def answer(route):
        path = urlparse(route.request.url).path
        if path == CREATE_PATH:
            sent.append(json.loads(route.request.post_data))
            status, body = answers.pop(0) if answers else posted()
            await route.fulfill(status=status, content_type="application/json", body=body)
        elif path == OWNER:
            await route.fulfill(content_type="application/json", body=json.dumps({"userId": ME}))
        else:
            await route.fulfill(content_type="text/html", body=page[0])

    def post(text, *names, audience="public", ai=False):
        media = tuple(tmp_path / name for name in names)
        for path in media:
            path.write_bytes(b"invented")
        kind = "video" if names[0].endswith(".mp4") else "photo" if len(names) == 1 else "carousel"
        return Post(kind=kind, text=text, media=media, audience=audience, ai_generated=ai, folder=tmp_path)

    (tmp_path / "profile").mkdir()
    async with browser_session(tmp_path / "profile") as context:
        async def publish(what, dry=False, me=ME):
            return await posting.publish(context, me, HANDLE, what, None if dry else lambda: clicks.append(len(sent)), timeout=10)

        async def failure(what, **options):
            with pytest.raises(InboxError) as caught:
                await publish(what, **options)
            return caught.value.code

        def shown(mode):
            assert "mode = 'plain'" in HTML
            page[0] = HTML.replace("mode = 'plain'", f"mode = '{mode}'")

        await context.route("**/*", answer)

        # Published, each with one click
        text = "Лето, (#солнце), #море#пляж \U0001f334 #sea!\nHi #tips\n\n\U0001f334 end"
        tags = ["#солнце", "#море", "#пляж", "#sea", "#tips"]
        assert await publish(post(text, "one.png", audience="friends", ai=True), dry=True) is None and sent == [] and clicks == []
        assert await publish(post(text, "one.png", audience="friends", ai=True)) == PHOTO
        assert await publish(post("", "clip.mp4", audience="private")) == VIDEO
        assert await publish(post("two", "one.png", "two.png")) == PHOTO
        shown("asks")
        assert await publish(post("asked", "clip.mp4")) == VIDEO
        assert sent == [{"text": text, "tags": tags, "audience": "Friends", "ai": True, "files": ["one.png"]},
                        {"text": "", "tags": [], "audience": "Only you", "ai": False, "files": ["clip.mp4"]},
                        {"text": "two", "tags": [], "audience": "Everyone", "ai": False, "files": ["one.png", "two.png"]},
                        {"text": "asked", "tags": [], "audience": "Everyone", "ai": False, "files": ["clip.mp4"]}]
        assert clicks == [0, 1, 2, 3]

        # Nothing was clicked
        before = len(clicks), len(sent)
        page[0] = HTML
        assert await failure(post("x", "one.png"), me="200") == "ACCOUNT_MISMATCH"
        shown("untagged")
        assert await failure(post("x #sea", "one.png")) == "HASHTAG_NOT_ACCEPTED"
        shown("stuck")
        assert await failure(post("x", "one.png")) == "UPLOAD_NOT_READY"
        page[0] = "<script>if (!location.pathname.startsWith('/login')) location.replace('/login')</script>"
        assert await failure(post("x", "one.png")) == "SIGNED_OUT"
        page[0] = "<div id='captcha-box'>Verify</div>"
        assert await failure(post("x", "one.png")) == "CHALLENGE"
        assert (len(clicks), len(sent)) == before

        # Clicked, but not published
        shown("silent")
        with pytest.raises(Refused, match="did not send the post"):
            await publish(post("silent", "one.png"))
        page[0] = HTML
        for refusal, reason in (((403, "{}"), "HTTP 403"), ((200, json.dumps({"status_code": 2158})), "error 2158"), (posted("0", 5), "error 5")):
            answers.append(refusal)
            with pytest.raises(Refused, match=reason):
                await publish(post("refused", "one.png"))
        for unclear in ((500, "{}"), (200, "{}"), posted(code=5)):
            answers.append(unclear)
            assert await failure(post("unclear", "one.png")) == "POST_UNCONFIRMED"
        assert len(context.pages) == 1
