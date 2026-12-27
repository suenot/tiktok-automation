"""What the pages of a signed-in account say when TikTok stops them."""

import re
from urllib.parse import urlparse

from inbox_automation import InboxError

HOME = "https://www.tiktok.com/"
SIGNED_OUT = re.compile(r"^/(login|signup|logout)(/|$)")
CAPTCHA = '[id^="captcha"], [class*="captcha"]'


def blocked(url: str) -> InboxError | None:
    if SIGNED_OUT.search(urlparse(url).path or "/"):
        return InboxError("SIGNED_OUT", "TikTok ended this session; run login again.")
    return None


async def why(page, otherwise: InboxError) -> InboxError:
    """What stopped the page, when it says so."""
    if blocked(page.url):
        return blocked(page.url)
    shown = page.locator(CAPTCHA)
    for place in range(await shown.count()):
        if await shown.nth(place).is_visible():
            return InboxError("CHALLENGE", "TikTok asks for a verification; run login again and pass it in the window.")
    return otherwise
