"""Input that leaves the trace a person leaves.

A page sees more than the value of a field. It sees which events arrived, in
what order, how far apart, and whether the browser marked them as
user-generated. Measured on a probe page that logs every event the TikTok
profile editor could log, entering the same 49-character text:

    locator.fill(text)     49 characters -> 1 beforeinput, 1 input, 0 keydown
    execCommand insertText 49 characters -> 1 input, no beforeinput, 0 keydown
    locator.type(delay=55) 49 keystrokes with 0-3 ms between keyup and keydown
    fabricated paste event isTrusted: false, clipboardData not a DataTransfer
    type_text(page, text)  49 keystrokes 42-186 ms apart, 258 mousemove samples
                           on the way to the field against 27 for a bare click

Nothing here fabricates an event: every event this module causes comes from
the browser and carries isTrusted: true.

Typing is not always the human answer either. Typing "a<palm emoji>b"
produced three input events but only two keydowns: a character outside ASCII
arrives without a keystroke. That is not a flaw to hide — it is exactly what
an emoji picker produces for a real person. So `enter_caption` types the ASCII
runs and inserts the rest, which is the trace a person at this keyboard
leaves.

The clipboard stays out of it. It belongs to whoever else is using the
machine, and a caption pasted in one piece keeps its hashtags as plain text:
Studio makes a hashtag only from a choice in its suggestion list.
"""
import random
import sys
import unicodedata

from .errors import PublishError

# A hand does not hold an interval. It produces a tight cluster of fast
# strokes with a long tail to the right, so the base is log-normal rather than
# the symmetric distribution this module started with: exp(4.75) is a 115 ms
# median, and the tail reaches past 230 ms without anything special happening.
KEY_LOGNORM = (4.75, 0.42)       # mu, sigma of ln(milliseconds)
KEY_MINIMUM_MS = 28
KEY_CEILING_MS = 900             # above this it is a pause, not a keystroke
WORD_BREAK_MS = (25, 110)        # a space ends a word and the hand regroups
SENTENCE_BREAK_MS = (220, 650)   # after . ! ? the eye goes to what comes next
LINE_BREAK_MS = (300, 900)       # a new line is a new thought
SHIFT_MS = (20, 70)              # a capital or a symbol costs a second finger
WORD_TEMPO = (0.82, 1.28)        # each word is typed at its own tempo
THINK_CHANCE = 0.035             # per character: a pause with nothing behind it
THINK_MS = (420, 1500)
TYPO_CHANCE = 0.014              # per letter: struck a neighbour, noticed, fixed
TYPO_NOTICE_MS = (110, 360)      # how long the wrong letter stands before Backspace
TYPO_RECOVER_MS = (90, 240)      # and the pause after erasing it

# Neighbours on a QWERTY keyboard: a slip lands next to the intended key, not
# on a random letter.
_NEIGHBOURS = {
    "a": "qwsz", "b": "vghn", "c": "xdfv", "d": "serfcx", "e": "wsdr",
    "f": "drtgvc", "g": "ftyhbv", "h": "gyujnb", "i": "ujko", "j": "huikmn",
    "k": "jiolm", "l": "kop", "m": "njk", "n": "bhjm", "o": "iklp",
    "p": "ol", "q": "wa", "r": "edft", "s": "awedxz", "t": "rfgy",
    "u": "yhji", "v": "cfgb", "w": "qase", "x": "zsdc", "y": "tghu",
    "z": "asx",
}
MOVE_STEPS = (22, 34)
MOVE_STEP_MS = (6, 18)
PRESS_MS = (55, 130)
AIM_MS = (90, 260)
SETTLE_MS = (250, 900)
MESSAGE_LIMIT_MS = 45_000       # all the pauses of one typed message together
CAPTION_LIMIT_MS = 100_000      # and of one caption, without the waits for hashtags

END_KEY = "Meta+ArrowDown" if sys.platform == "darwin" else "Control+End"
SUGGESTIONS = ".mention-list-popover [role=option]"
# The first line of every suggestion, and whether Enter would choose it.
OFFERED = "all => all.map(e => [e.innerText.split('\\n')[0].trim(), e.className.includes('focused')])"
# How far into its line the caret is, in the units of the page.
CARET = """() => {
  const {anchorNode: node, anchorOffset: offset} = getSelection();
  const block = node && (node.nodeType === 3 ? node.parentElement : node).closest('[data-block]');
  if (!block) return null;
  const before = document.createRange();
  before.setStart(block, 0);
  before.setEnd(node, offset);
  return before.toString().length;
}"""
SUGGESTED_WITHIN = 10_000        # ms for Studio's search to offer a hashtag
ASK_AGAIN = 14                   # quarters of a second after which the list is asked for again
LIST_OPENS_WITHIN = 3_000        # ms after which a list that did not open stays closed


def _cursor(page):
    return getattr(page, "_human_cursor", (12.0, 12.0))


async def move_to(page, x, y, rng=random):
    """Travel to a point along an eased arc instead of teleporting to it."""
    start_x, start_y = _cursor(page)
    steps = rng.randint(*MOVE_STEPS)
    bow = rng.uniform(-0.22, 0.22)
    distance = ((x - start_x) ** 2 + (y - start_y) ** 2) ** 0.5
    for index in range(1, steps + 1):
        progress = index / steps
        eased = progress * progress * (3 - 2 * progress)
        arc = bow * (1 - (2 * progress - 1) ** 2) * distance * 0.12
        await page.mouse.move(start_x + (x - start_x) * eased,
                              start_y + (y - start_y) * eased + arc)
        await page.wait_for_timeout(rng.randint(*MOVE_STEP_MS))
    page._human_cursor = (x, y)


async def click(page, locator, rng=random):
    """Click where a hand would land: inside the control, not dead centre."""
    await locator.scroll_into_view_if_needed()
    box = await locator.bounding_box()
    if not box:
        raise ValueError("Control is not visible; cannot click it as a person would.")
    x = box["x"] + box["width"] * rng.uniform(0.35, 0.65)
    y = box["y"] + box["height"] * rng.uniform(0.35, 0.65)
    await move_to(page, x, y, rng)
    await page.wait_for_timeout(rng.randint(*AIM_MS))
    await page.mouse.down()
    await page.wait_for_timeout(rng.randint(*PRESS_MS))
    await page.mouse.up()


def _shifted(character):
    return character.isupper() or character in "~!@#$%^&*()_+{}|:\"<>?"


def intervals(text, rng=random):
    """The pause before each character, in milliseconds.

    The shape matters more than the centre. A constant interval is what reads
    as a machine, and so does a symmetric one: real intervals pile up near the
    median and trail off to the right, and they are interrupted by pauses that
    belong to the sentence rather than to the keys — after a full stop, at a
    line break, and now and then for no visible reason at all.
    """
    values = []
    tempo = rng.uniform(*WORD_TEMPO)
    previous = ""
    for character in text:
        delay = min(KEY_CEILING_MS, rng.lognormvariate(*KEY_LOGNORM)) * tempo
        if _shifted(character):
            delay += rng.randint(*SHIFT_MS)
        if character == " ":
            delay += rng.randint(*WORD_BREAK_MS)
            tempo = rng.uniform(*WORD_TEMPO)   # the next word has its own pace
        if character == "\n":
            delay += rng.randint(*LINE_BREAK_MS)
        if previous in ".!?" and character == " ":
            delay += rng.randint(*SENTENCE_BREAK_MS)
        if rng.random() < THINK_CHANCE:
            delay += rng.randint(*THINK_MS)
        values.append(max(KEY_MINIMUM_MS, int(delay)))
        previous = character
    return values


def plan(text, rng=random):
    """Keystrokes to perform, as (key, pause_after_ms) pairs.

    Some of them are wrong. A person typing a long caption strikes a
    neighbouring key now and then, sees it, and takes it back, and the trace
    of that — a letter, a pause, a Backspace — is the hardest thing for a
    machine to fake by accident. The slips never land inside a hashtag or a
    mention, because a half-typed tag opens a suggestion list and the
    correction would then be fighting the platform's own UI.
    """
    steps, hot = [], False
    for character, delay in zip(text, intervals(text, rng)):
        if character in "#@":
            hot = True
        elif character.isspace():
            hot = False
        slip = (not hot and character.isalpha() and character.lower() in _NEIGHBOURS
                and rng.random() < TYPO_CHANCE)
        if slip:
            wrong = rng.choice(_NEIGHBOURS[character.lower()])
            steps.append((wrong.upper() if character.isupper() else wrong,
                          rng.randint(*TYPO_NOTICE_MS)))
            steps.append(("\b", rng.randint(*TYPO_RECOVER_MS)))
        steps.append((character, delay))
    return steps


async def type_text(page, text, rng=random, pace=1):
    """Type one character at a time, at a pace that varies the way a hand does.

    Including the occasional wrong key, taken back immediately; see `plan`.
    """
    for key, delay in plan(text, rng):
        if key == "\b":
            await page.keyboard.press("Backspace")
        else:
            await page.keyboard.type(key)
        await page.wait_for_timeout(delay * pace)


async def settle(page, rng=random):
    """Pause the way a person does between finishing one control and the next."""
    await page.wait_for_timeout(rng.randint(*SETTLE_MS))


def segments(text):
    """Split text into runs a hand can produce and runs it cannot.

    A keyboard cannot type an emoji: typing one produced an input event with
    no keystroke behind it. A person inserts it from the emoji picker, and the
    picker produces exactly that — text arriving without a keystroke. So the
    ASCII runs are typed and the rest is inserted, which is what a person at
    this keyboard would leave behind.
    """
    runs, current, kind = [], "", None
    for character in text:
        typable = character.isascii()
        if kind is None or typable == kind:
            current += character
        else:
            runs.append((kind, current))
            current = character
        kind = typable
    if current:
        runs.append((kind, current))
    return runs


def _in_word(character):
    return character == "_" or unicodedata.category(character)[0] in "LMN"


def caption_parts(line):
    """One line as (is_hashtag, text) pairs. A hashtag is # with letters, digits or _ after it, and nothing of a word before it."""
    parts, start, index = [], 0, 0
    while index < len(line):
        end = index + 1
        if line[index] == "#" and (index == start or not _in_word(line[index - 1])):
            while end < len(line) and _in_word(line[end]):
                end += 1
            if end > index + 1:
                if start < index:
                    parts.append((False, line[start:index]))
                parts.append((True, line[index:end]))
                start = end
        index = end
    if start < len(line):
        parts.append((False, line[start:]))
    return parts


def hashtags(text):
    return [part for line in text.split("\n") for tag, part in caption_parts(line) if tag]


async def enter_caption(page, text, rng=random):
    """Write a caption into Studio's focused, empty description, and choose every hashtag from the list Studio offers for it.

    Only a chosen hashtag becomes a link in the published post; the same
    characters typed or pasted stay plain text. A line is written first and its
    hashtags are chosen afterwards, the last one first: the editor loses text
    outside ASCII that is inserted after a chosen hashtag.
    """
    pace = min(1, CAPTION_LIMIT_MS / max(1, sum(intervals(text, rng))))
    for number, line in enumerate(text.split("\n")):
        if number:
            await page.keyboard.press("Enter")
            await page.wait_for_timeout(rng.randint(*LINE_BREAK_MS) * pace)
        parts, written, places = caption_parts(line), "", []
        for index, (tag, part) in enumerate(parts):
            written += part
            if tag:
                # Studio takes everything up to the next space for the hashtag, a comma too.
                apart = index + 1 < len(parts) and not parts[index + 1][1].startswith(" ")
                places.append((part, _units(written), apart))
                written += " " * apart
        if written.isascii():
            await type_text(page, written, rng, pace)
        else:
            # A whole line inserted into an empty one breaks the editor and, about one time in six, takes the page down.
            await page.keyboard.insert_text(written[0])
            await page.wait_for_timeout(100)
            await page.keyboard.press("ArrowRight")  # the caret stays in front of that character
            await page.wait_for_timeout(rng.randint(180, 320))
            await page.keyboard.insert_text(written[1:])
            await page.wait_for_timeout(rng.randint(180, 320))
            await page.keyboard.press(END_KEY)
            await page.wait_for_timeout(rng.randint(180, 520))
        for tag, end, apart in reversed(places):
            await _choose_hashtag(page, tag, end, apart, rng)
        if places:
            await page.keyboard.press(END_KEY)
        if parts and not parts[-1][0] and any(mark in line.rsplit(" ", 1)[-1] for mark in "#@"):
            await _close_suggestions(page)  # with the list open, Enter would choose from it


def _units(text):
    """The length a page counts, in which an emoji can be two."""
    return len(text.encode("utf-16-le")) // 2


async def _choose_hashtag(page, tag, end, apart, rng):
    """Move the caret back to the end of the hashtag, which opens the list, and choose the hashtag there."""
    while (await page.evaluate(CARET) or 0) > end:
        await page.keyboard.press("ArrowLeft")
        await page.wait_for_timeout(rng.randint(15, 45))
    for turn in range(1, 1 + SUGGESTED_WITHIN // 250):
        await page.wait_for_timeout(250)
        if turn % ASK_AGAIN == 0:  # now and then the list comes without the hashtag itself; moving the caret asks for it again
            await page.keyboard.press("ArrowLeft")
            await page.wait_for_timeout(rng.randint(300, 600))
            await page.keyboard.press("ArrowRight")
            continue
        names = await page.locator(SUGGESTIONS).evaluate_all(OFFERED)
        if [tag, True] in names:
            break
        if [tag, False] in names:
            await page.keyboard.press("ArrowDown")
    else:
        raise PublishError("HASHTAG_NOT_ACCEPTED", "Studio did not offer every hashtag of the caption, so it would stay plain text.", 3)
    await page.wait_for_timeout(rng.randint(120, 320))
    await page.keyboard.press("Enter")
    await page.wait_for_timeout(rng.randint(250, 500))
    if (await page.evaluate(CARET) or 0) > end:
        await page.keyboard.press("Backspace")  # the space Studio puts after a hashtag that ends its line
    if apart:
        await page.keyboard.press("Delete")
    await page.wait_for_timeout(rng.randint(120, 320))


async def _close_suggestions(page):
    for _ in range(LIST_OPENS_WITHIN // 250):
        if await page.locator(SUGGESTIONS).count():
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(250)
            return
        await page.wait_for_timeout(250)


async def type_message(page, text, rng=random):
    """Type a message into the focused chat field, which sends on Enter with any modifier.

    Enter is therefore never pressed: Control+M is the field's own key for a
    new line on every system (the field is a Draft.js editor). Inserted text
    is no way around it, because the editor drops the line breaks in it. The
    clipboard stays out of it: it is global, and a message is private. A long
    message keeps the rhythm and is typed faster.

    The caret stays in front of a character outside ASCII that starts a line,
    so ArrowRight moves it on; at the end of the text that key does nothing.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    pauses = intervals(text, rng)
    pace = min(1, MESSAGE_LIMIT_MS / max(1, sum(pauses)))
    previous = "\n"
    for character, pause in zip(text, pauses):
        if character == "\n":
            await page.keyboard.press("Control+m")
        else:
            await page.keyboard.type(character)
            if previous == "\n" and not character.isascii():
                await page.keyboard.press("ArrowRight")
        previous = character
        await page.wait_for_timeout(pause * pace)
