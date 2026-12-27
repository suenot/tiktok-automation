"""A post of the signed-in account through TikTok Studio, with one click on Post.

It works in the browser of the running service, on a page of its own. `tiktok-publish` keeps its own profile and journal
and shares the form with it.
"""

import asyncio
import time
from urllib.parse import urlparse

from inbox_automation import InboxError, Kind, Publishing, Refused
from playwright.async_api import Error as PageError

from .browser import TikTokStudio, creates, item_ids
from .errors import PublishError
from .media import probe_video
from .session import HOME, blocked, why

UPLOAD = HOME + "tiktokstudio/upload?from=webapp&lang=en&tab="
OWNER_PATH = "/tiktokstudio/api/web/user"
PHOTOS = (".jpg", ".jpeg", ".png", ".webp")
PRIVACY = {"public": "everyone", "friends": "friends", "private": "only-you"}
SLOWEST = 250_000   # bytes a second an upload may be slow at before it counts as stuck
PROCESSING = 300    # seconds TikTok may work on the files after the upload
ANSWER_WITHIN = 120 # seconds for TikTok's answer to the click
START_WITHIN = 30   # seconds after the click in which the page asks for the post


def is_photo(head: bytes) -> bool:
    return head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or head[:4] == b"RIFF" and head[8:12] == b"WEBP"


def check(post):
    if post.kind != "video":
        for path in post.media:
            with path.open("rb") as stream:
                if not is_photo(stream.read(12)):
                    raise InboxError("INVALID_MEDIA", "TikTok takes JPEG, PNG and WebP photos.")
        return
    try:
        probe_video(post.media[0])
    except PublishError as error:
        if error.code != "FFPROBE_MISSING":  # without ffprobe TikTok decides about the file, still before the click
            raise InboxError("INVALID_MEDIA", "This video cannot be read.") from None


PUBLISHING = Publishing(
    kinds=(Kind("photo", (1, 1), PHOTOS, 20 * 1024**2), Kind("carousel", (2, 35), PHOTOS, 20 * 1024**2), Kind("video", (1, 1), (".mp4", ".mov", ".webm"), 1024**3)),
    max_text=4000, audiences=tuple(PRIVACY), ai_label=True, check=check)


async def publish(context, me: str, handle: str, post, before_send, timeout=45) -> str | None:
    """Fill in Studio's form and click Post once. Without before_send everything but the click is checked. Returns the address of the post."""
    studio = TikTokStudio(context, post.folder / "studio")
    page = studio.page = await context.new_page()
    clicked = False
    try:
        try:
            await _open(page, me, "video" if post.kind == "video" else "photo", timeout)
            button = await _filled_in(studio, post, timeout)
        except PublishError as error:
            raise await why(page, InboxError(error.code, error.message, 3)) from None
        if before_send is None:
            return None
        asked, answers = [], []
        page.on("request", lambda r: asked.append(r) if creates(r) else None)
        page.on("response", lambda r: answers.append(r) if creates(r.request) else None)
        before_send()
        clicked = True
        await button.click(no_wait_after=True, timeout=30_000)
        return await _posted(studio, handle, post, asked, answers)
    finally:
        if not clicked:
            await _discard(page)
        await page.close()


async def _open(page, me, tab, timeout):
    """Open the upload form and compare the account with the one whose messages this service reads."""
    owner = asyncio.get_running_loop().create_future()
    page.on("response", lambda r: owner.set_result(r) if urlparse(r.url).path == OWNER_PATH and not owner.done() else None)
    await page.goto(UPLOAD + tab, wait_until="domcontentloaded", timeout=timeout * 1000)
    try:
        async with asyncio.timeout(timeout):
            who = str((await (await owner).json())["userId"])
            await page.locator("input[type=file]").first.wait_for(state="attached", timeout=timeout * 1000)
    except (TimeoutError, PageError, ValueError, KeyError, TypeError):
        raise await why(page, InboxError("PAGE_CHANGED", "TikTok Studio did not open its upload form.", 3)) from None
    if who != me:
        raise InboxError("ACCOUNT_MISMATCH", "TikTok Studio is signed in to another account; run login again.")


async def _filled_in(studio, post, timeout):
    page, form = studio.page, (post.text, PRIVACY[post.audience], post.ai_generated)
    await page.locator("input[type=file]").set_input_files([str(path) for path in post.media])
    try:
        await page.locator('[contenteditable="true"]').first.wait_for(state="visible", timeout=timeout * 1000)
    except PageError:
        raise PublishError("UPLOAD_NOT_READY", "TikTok Studio did not take the files.", 3) from None
    await studio.dismiss_editor_onboarding()
    await studio.fill_form(*form)
    button = await studio.ready_to_post(120 + sum(path.stat().st_size for path in post.media) / SLOWEST + PROCESSING)
    await studio.verify_form(*form)
    try:
        await button.click(trial=True, timeout=30_000)
    except PageError:
        raise PublishError("UI_CHANGED", "Something covers the Post button.", 3) from None
    return button


async def _posted(studio, handle, post, asked, answers) -> str | None:
    """The page asks for the post right after the click, because the files are uploaded by then."""
    page, started = studio.page, time.monotonic()
    refusal, continued = None, False
    while time.monotonic() - started < (ANSWER_WITHIN if asked or continued else START_WITHIN):
        if not asked and not continued:
            continued = await studio.continue_to_post()
        if answers:
            answer = answers.pop(0)
            refusal, items = await _outcome(answer)
            if items:
                return f"{HOME}@{handle}/{'video' if post.kind == 'video' else 'photo'}/{items[0]}"
            if refusal:
                await asyncio.sleep(3)  # the page may ask again by itself
                if len(asked) == 1:
                    break
        if problem := blocked(page.url):
            if asked:
                break  # the post may exist, which matters more than the ended session
            raise problem
        await asyncio.sleep(0.25)
    await page.close()  # from here on the page cannot ask any more
    if not asked:
        raise Refused("POST_NOT_STARTED", "TikTok Studio did not send the post after the click; it can hold a post back after its own content check.")
    if refusal and len(asked) == 1:
        raise Refused("POST_REFUSED", f"TikTok did not take the post ({refusal}).")
    raise InboxError("POST_UNCONFIRMED", "TikTok did not confirm the new post; look at the profile before another request.", 4)


async def _outcome(answer) -> tuple[str | None, list[str]]:
    """A clear refusal, or the id of the new post. Neither means that nothing is known."""
    if 400 <= answer.status < 500:
        return f"HTTP {answer.status}", []
    try:
        told = await asyncio.wait_for(answer.json(), 20)
        codes = [told["status_code"], *(each.get("status_code", 0) for each in told.get("single_post_resp_list") or [])]
    except Exception:
        return None, []
    items = item_ids(told)
    if any(codes) and not items:
        return f"error {next(filter(None, codes))}", []
    return None, items if len(items) == 1 and not any(codes) else []


async def _discard(page):
    """Studio keeps an unfinished post in the browser and offers it the next time. Leaving it there does no harm."""
    try:
        await page.get_by_role("button", name="Discard", exact=True).filter(visible=True).last.click(timeout=3000)
        await page.get_by_role("button", name="Discard edits", exact=True).click(timeout=3000)
        await page.wait_for_timeout(500)
    except PageError:
        pass
