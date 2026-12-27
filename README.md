# tiktok-automation

Read and answer TikTok direct messages, and publish photos, carousels and videos, from your own account: from the command line, or through a small local HTTP API.
It drives TikTok's own web page in [Camoufox](https://github.com/daijro/camoufox), so it needs no API key.

| Command | What it does |
|---|---|
| `tiktok-automation` | Direct messages: list conversations, read, send. Posts: a photo, a carousel or a video. Both also through a local HTTP service with new-message events |
| `tiktok-publish` | Publishing for a campaign: captions from a metadata file, a video cover, and a check of the published post |

> **Know the risk.** TikTok's rules restrict automated access. TikTok may ask for a verification, limit the account or suspend it. Use this only for your own account and at a human pace. It is not a tool for mass outreach: `tiktok-automation` sends at most 40 direct messages and publishes at most 5 posts a day for an account unless you change that. `tiktok-publish` has no daily limit.

## Install

Needs Python 3.12 or 3.13 and [uv](https://docs.astral.sh/uv/getting-started/installation/). macOS or Linux; on Linux also `xvfb`.

```sh
git clone https://github.com/suenot/tiktok-automation
cd tiktok-automation
uv sync --locked
uv run python -m camoufox fetch
uv run tiktok-automation --version
```

On Linux install the platform packages Camoufox requires, too.

Dependencies are pinned in `pyproject.toml` and `uv.lock`: Camoufox 0.5.7 with its paired browser 156.0.1-beta.34, Playwright 1.60.0, [inbox-automation](https://github.com/suenot/inbox-automation) 0.4.0 and [metadata-automation](https://github.com/suenot/metadata-automation) 0.2.0. `CAMOUFOX_EXECUTABLE_PATH` selects an already installed paired browser.

The two commands keep separate browser profiles, so sign in once for each one you use.

## Direct messages

### Sign in

```sh
uv run tiktok-automation login --account main
```

A browser window opens. Sign in there; the window closes by itself. The password goes only to TikTok's page.

### Command line

Every command prints one line of JSON to stdout; diagnostics go to stderr.

```sh
uv run tiktok-automation accounts
uv run tiktok-automation conversations --account main --limit 20
uv run tiktok-automation messages --account main --conversation 0:1:100:200 --limit 20
uv run tiktok-automation send --account main --conversation 0:1:100:200 --request-id hello-1 --text "Hello"
uv run tiktok-automation status --account main --request-id hello-1
uv run tiktok-automation logout --account main
```

| Exit code | Meaning |
|---|---|
| 0 | Done |
| 2 | Wrong input, or a sign-in is needed |
| 3 | Failed before anything was sent |
| 4 | The message left, but TikTok did not confirm it or refused it, or the result could not be saved. Look at the conversation; the same request is never sent again |

`messages --before MESSAGE_ID` reads the messages before that one.

A `--request-id` names one message. Once the message has left, repeating the command returns the first result and does not send twice; a request that failed before that (exit code 3) is tried again. `send --dry-run` opens the conversation, types the message, checks it, clears the field and does not click Send.

Reading leaves a conversation unread on TikTok. Sending does not, and neither does `--dry-run`: both open the conversation in a tab of their own, and TikTok's page marks an open conversation as read.

### Posts

```sh
uv run tiktok-automation publish --account main --request-id post-1 --text "Good morning #sea" --media photo.jpg --dry-run
uv run tiktok-automation publish --account main --request-id post-1 --text "Good morning #sea" --media photo.jpg
```

A post holds one photo, a carousel of 2 to 35 photos (JPEG, PNG or WebP, up to 20 MB each) or one video (MP4, MOV or WebM, up to 1 GB), and a description of up to 4000 characters. `--audience` is `public` (the default), `friends` or `private`. `--ai-generated` turns on TikTok's AI label. Photo posts go out without a title.

Every hashtag is chosen from the list TikTok Studio offers for it, because only a chosen one becomes a link. When Studio does not offer a hashtag, nothing is posted. A mention such as `@name` stays plain text.

The same rules apply as for messages: one click for each `--request-id`, and a request whose outcome is unknown (exit code 4) is never sent again. When TikTok answers the click with a clear no, nothing was published and the request may be tried again. `--dry-run` uploads the files to TikTok Studio, fills in the form, checks it, discards it and does not click Post. If Studio does not let go of the draft, it offers it again at the next upload; it is not published.

### Local service

```sh
export TIKTOK_AUTOMATION_TOKEN="$(openssl rand -hex 24)"
uv run tiktok-automation serve --port 8801
```

The service keeps one headless browser open per account and listens on 127.0.0.1 only. Every request needs `Authorization: Bearer <token>`.

| Request | Answer |
|---|---|
| `GET /health` | `{status, version, core}` |
| `GET /accounts` | `{accounts: [{account, name, handle, status, error}]}`; status is `signing_in`, `starting`, `ready`, `signed_out` or `error` |
| `POST /accounts` | Opens a sign-in window for a new account: `202 {account, status}` |
| `POST /accounts/{account}/login` | Opens a sign-in window for an account that was signed out |
| `DELETE /accounts/{account}` | Deletes the session from this computer |
| `GET /accounts/{account}/conversations?limit=20` | `{conversations: [...]}`, latest first |
| `GET /accounts/{account}/conversations/{id}/messages?limit=20&before=MESSAGE_ID` | `{messages: [...]}`, newest first |
| `POST /accounts/{account}/conversations/{id}/messages` | Body `{text, request_id}`; answers `{status, message, error}` |
| `GET /publishing` | What a post may hold: `{publishing: {kinds, max_text, audiences, ai_label, daily_posts}}` |
| `POST /accounts/{account}/posts` | Multipart body: first the part `post` with JSON `{request_id, text, audience, ai_generated}`, then every file as a part `media`. `202` with the post while it is being published |
| `GET /accounts/{account}/posts?limit=20` | `{posts: [...]}`, latest first |
| `GET /accounts/{account}/posts/{request_id}` | `{request_id, status, kind, text, audience, url, error, updated_at}` |
| `GET /events?after=CURSOR&wait=25` | Waits for new messages: `{events: [{account, conversation, message}], cursor, reset}`. `reset: true` means events may have been missed, so read the conversations again |

Errors are `{error: {code, message}}`. TikTok's page hears of a new message at once, and the service listens to what the page is told; without such news it asks for the list of conversations once a minute.

[linkedin-automation](https://github.com/suenot/linkedin-automation), [x-automation](https://github.com/suenot/x-automation), [instagram-automation](https://github.com/suenot/instagram-automation) and [pinterest-automation](https://github.com/suenot/pinterest-automation) serve the same API for LinkedIn, X, Instagram and Pinterest.

### Settings

| Variable | Default | |
|---|---|---|
| `TIKTOK_AUTOMATION_STATE_DIR` | `~/.local/state/tiktok-automation` | Browser profiles and the send journal, readable only by you |
| `TIKTOK_AUTOMATION_DAILY_SENDS` | `40` | Messages an account may send in 24 hours |
| `TIKTOK_AUTOMATION_DAILY_POSTS` | `5` | Posts an account may publish in 24 hours |
| `TIKTOK_AUTOMATION_TOKEN` | | Secret for `serve` |

The journal keeps a digest of each message, not its text. Of a post it keeps the first 280 characters of the text and answers with them as `text`; the uploaded files are removed after the publish.

### Limits

Checked on the live site with an empty inbox: opening with a saved session, asking for the conversations, groups and message requests, and asking for a history. Reading real conversations and sending were so far checked only in the real browser against an invented page built like TikTok's, and typing also in the editor component TikTok uses (Draft.js).

Posts were checked in the live TikTok Studio up to the Post button, without the click: a photo, a carousel and videos, with all three audiences, the AI label, and descriptions with hashtags, emoji and several lines. The click and TikTok's answers were checked against an invented page only; the address of a photo post is taken from its id and was not seen live.

These parts still need people with real accounts: [testers wanted](https://github.com/suenot/tiktok-automation/issues/8).

Text messages of up to 6000 characters in existing conversations; most emoji count as two. A message takes about ten seconds, a long one up to a minute, because it is typed key by key. Only a conversation that TikTok's page shows in its list can be answered. Shared videos, pictures and stickers are listed by kind; they are not downloaded or sent. Accept a message request on TikTok before answering it.

## Publishing

`tiktok-publish` publishes one finished local video through TikTok Studio and Camoufox. Calling services own their queues and schedules.

**Status: the second video was published and reconciled through the CLI.** On 2026-10-08 the Key West video passed `accept-ui` with the original 1080×1920 MP4, exact caption, Everyone, AI label and custom cover. The one Post click redirected directly to Posts without a personal success dialog. Its observed `/tiktok/web/project/post/v1/` response contained one new item ID. The saved request was reconciled after checking that exact [public video](https://www.tiktok.com/@caribbeanawesome/video/7694038272544230657), author, caption, persisted Everyone audience, absence of review, AI label, 41-second playback and visual content. The journal status is `published`; no second Post was clicked.

The earlier 2026-10-07 login, pre-submit acceptance and existing-post verification also passed. Linux virtual display behavior remains unverified.

The TikTok plan and shared publishing contract define the interface and acceptance gates.

### Publishing account and state

Publishing also needs `ffprobe` from ffmpeg. On macOS install ffmpeg through Homebrew; on Debian/Ubuntu use the distribution's ffmpeg package. Linux `--headless` uses Camoufox's virtual display and requires `Xvfb`.

```sh
export TIKTOK_PUBLISH_STATE_DIR="$PWD/.local/state"
uv run tiktok-publish login --account caribbean
uv run tiktok-publish accounts list
```

To transfer an existing Firefox login for an account without a Camoufox profile, quit Firefox:

```sh
uv run tiktok-publish login --account caribbeanawesome --handle caribbeanawesome \
  --import-firefox '/absolute/path/to/Firefox/Profiles/example.default-release'
```

Firefox is only the cookie source. The importer reads a consistent in-memory SQLite snapshot, restricts cookies to `tiktok.com` and its subdomains, preserves host/path scope, and skips expired, container and partitioned cookies. It rejects unreviewed schemas and an existing Camoufox profile. Cookie values are never printed or saved as an export. The CLI verifies the expected `--handle` from authenticated navigation in Camoufox before binding the alias; a mismatch removes the newly imported profile. Later invocations use that private persistent Camoufox session. `--handle` can also constrain interactive login.

`login` opens a separate visible Camoufox profile. Finish the interactive login and 2FA there, then press Enter in the terminal. On macOS/Linux stdin readiness is awaited through the event loop: timeout or cancellation removes that reader and closes the session without waiting for a blocked input thread. The CLI binds the alias to the exact username read from authenticated TikTok navigation's Profile anchor, including the observed `nav-profile` control. A display name cannot establish a binding. Re-login cannot change that binding, and another alias cannot bind to the same username. Subsequent invocations reuse the same persistent profile and the same private fingerprint JSON; no repeated login or one-off browser script is needed unless TikTok expires the session.

The publisher checks the browser's `version.json` before launching and rejects a different build. [Camoufox installation](https://camoufox.com/python/installation/), [persistent context options](https://camoufox.com/python/usage/), and [Linux virtual display](https://camoufox.com/python/virtual-display/) describe upstream setup. `CAMOUFOX_EXECUTABLE_PATH` is supported upstream for an explicitly installed matching executable with the browser release's `version.json` in a parent directory; isolated verification uses this to avoid changing another project's global active browser. On macOS an isolated custom installation also needs `application.ini` beside the executable, linked from `../Resources/application.ini`, so upstream can read the Firefox version.

The state directory defaults to `~/.local/share/tiktok-publish`. Set `TIKTOK_PUBLISH_STATE_DIR` to an absolute path for service calls, or pass `--state-dir PATH` after the subcommand. Keep the same directory for login, publishing, status and reconciliation regardless of the calling process's working directory.

### Publish and call from another process

```sh
uv run tiktok-publish publish \
  --account caribbean --request-id caribbean-2026-10-06-001 \
  --video /absolute/path/video.mp4 --caption-file /absolute/path/caption.txt \
  --privacy everyone --ai-generated --cover /absolute/path/cover.png

uv run tiktok-publish status --account caribbean --request-id caribbean-2026-10-06-001
```

`--privacy` is required: `everyone`, `friends`, or `only-you`. An unavailable or unreadable audience stops the command before Post. `--ai-generated` defaults to false; the script explicitly checks the toggle state and the enabled preview label. `--cover` accepts a local PNG/JPEG, uploads it through Edit cover → Upload cover image and waits for the accepted image and Save. An omitted cover uses Studio's video cover. The caption is typed into the editor, and every hashtag is chosen from Studio's list, so it becomes a link in the post; a hashtag Studio does not offer stops the command before Post. The clipboard is not used. The editor receives the exact UTF-8 file content, including whitespace and line breaks; the pre-submit check requires exact text. Published TikTok captions can collapse spaces and line breaks. Confirmation permits only ASCII space/tab/newline runs to render as one space, preserving all words, hashtags, emoji and their order. No caption source means an empty description. `--caption-file` and `--metadata-file` are mutually exclusive.

```sh
uv run tiktok-publish publish \
  --account caribbean --request-id caribbean-2026-10-06-002 \
  --video /absolute/path/video.mp4 \
  --metadata-file /absolute/path/metadata.json --privacy everyone
```

The full metadata envelope is validated with the pinned package's bundled JSON schemas and semantic checks. Schema version `1.0.0` requires all nine platform blocks; `2.0.0` requires all ten, including Pinterest. The same complete `2.0.0` file is also accepted by the Facebook and Instagram CLIs using this dependency. The CLI takes `platforms.tiktok.caption` verbatim; it does not append the hashtags array. Input JSON cannot override media, account, request ID or audience. No schema is copied into this repository or downloaded from an input `$ref`.

By default publishing opens a visible browser and has a total 1800-second timeout. Pass `--timeout-seconds N` for a different positive deadline. `--headless` uses headless mode on macOS and `headless="virtual"` on Linux. Use the visible mode for initial login and live acceptance.

Before publishing a new request, rehearse the editor without clicking Post:

```sh
uv run tiktok-publish accept-ui --account caribbeanawesome \
  --video /absolute/path/video.mp4 --metadata-file /absolute/path/metadata.json \
  --privacy everyone --ai-generated --cover /absolute/path/cover.jpg
```

`accept-ui` uploads disposable private media copies and runs the same pre-submit checks, then closes Camoufox. It returns `accepted`, `submitted: false`, and a private editor screenshot if available. It never calls Post, creates a request journal entry, or confirms publication. The already published [first video](https://www.tiktok.com/@caribbeanawesome/video/7693602273901022482) must be inspected using its existing URL; do not publish it again under a new request ID.

For a service, invoke the installed entry point directly and parse its one JSON line:

```python
import json
import subprocess

call = subprocess.run(
    ["/absolute/path/tiktok-automation/.venv/bin/tiktok-publish", "publish",
     "--state-dir", "/absolute/path/tiktok-automation/.local/state",
     "--account", "caribbean", "--request-id", "job-123",
     "--video", "/absolute/path/video.mp4", "--privacy", "everyone"],
    capture_output=True, text=True,
)
result = json.loads(call.stdout)
```

Every command, including invalid arguments and `--help`, emits one JSON object on one stdout line. Help text is the JSON `help` field. Diagnostics go to stderr. Publishing and status results contain `platform`, `account`, `request_id`, `status`, `post_url` and `error` (null or `{code, message}`). Login returns `authenticated`; account listing returns `ok` with saved aliases, usernames and canonical profile URLs, without session data.

| Exit | Publish / reconcile result |
| --- | --- |
| 0 | Confirmed or cached `published`. |
| 2 | Invalid arguments/media/metadata, account mismatch, login required, unavailable audience, or request conflict before Post. |
| 3 | Busy profile, browser/tooling/UI failure before Post. |
| 4 | `uncertain` after the submission boundary; no automatic repost. |

`status` returns 0 for any found journal record, including `uncertain`, and 2 for an invalid/missing account/request pair. Successful login and account listing return 0; their input/login errors return 2 and technical errors return 3.

### Journal, confirmation and reconciliation

An account lock covers the entire browser session and journal update. A concurrent invocation fails immediately with `PROFILE_BUSY`; there is no internal queue. Before opening the browser, the CLI copies the readable regular video and optional cover into a request directory, validates the video with ffprobe, hashes the copies and uploads only those snapshots. Source changes cannot alter the bytes being uploaded. Actual formats, duration, dimensions and size limits are decided by the current Studio editor; local checks do not invent TikTok limits or transcode the file.

The SQLite key is `(account, request_id)`. Its fingerprint includes the original absolute paths, exact caption, SHA-256 of each copied file, privacy, AI label and cover choice. A request ID with changed arguments is rejected before opening a browser. After a pre-submit failure, a retry additionally rechecks caption and media bytes. A saved `published` or `uncertain` result returns without reading media, opening a browser or clicking Post; the original arguments are compared with the record, and the saved caption/media snapshot remains authoritative. Reusing the same filename after changing its content does not create a new post with an already terminal ID.

Immediately before the one Post click, the CLI rechecks the exact account, caption, audience, AI label, saved-cover step and Now radio. It atomically commits `submitting` first. A timeout, crash, closed browser or failed confirmation thereafter produces `uncertain` (exit 4). A crash leaving `submitting` is recovered as `uncertain`; `status` reports that interpretation without mutating the record. No retry path clicks Post again.

Confirmation first waits for a personal View post/View video link in this editor's Post success dialog. If Studio redirects without that dialog, the CLI accepts only one item ID from the observed successful `/tiktok/web/project/post/v1/` response to this Post click. It then verifies that exact ID's account username and caption from structured item data with only this whitespace normalization, waits for that exact URL in the asynchronously loaded Posts list, and reads its persisted audience. A matching caption or a new entry in the general Posts list cannot identify the uploaded bytes: another client could concurrently publish the same caption. This implementation therefore never chooses an ID by comparing those lists.

The 2026-10-08 live Post returned one item ID through the publish response and redirected to the Posts list. Response diagnostics save only the request path, HTTP/API status, top-level keys and numeric item IDs in a private file; they omit request bodies, captions, cookies and query strings. A missing or ambiguous causal response still returns `uncertain`, `post_url: null`, and `CAUSAL_POST_ID_MISSING` for same-request inspection.

Studio was also observed to initially list a requested Everyone post as Only me. The CLI does not change any submitted post's audience. A mismatch remains `uncertain` for explicit inspection and correction of that identified post by the operator. For Everyone, successful confirmation additionally checks an unauthenticated fetch for the exact post, `privateItem: false` and a playable URL. If HTTP returns a JavaScript challenge without post data, it tries a separate Camoufox browser context with no inherited cookies or storage state. Missing guest evidence still returns `uncertain`.

`Content under review` remains `uncertain` with `post_url` only when that ID came from this Post's success link or publish response and its author/caption were verified. After TikTok completes review or an operator corrects the known post's audience, explicitly check this saved post with:

```sh
uv run tiktok-publish reconcile \
  --account caribbean --request-id caribbean-2026-10-06-001
```

`reconcile` checks only the saved URL, author, ID, caption, audience and absence of review. It does not upload, click Post or change privacy. A successful check changes the journal to `published`; otherwise it keeps `uncertain`.

When the original result has `post_url: null`, manually find the specific post and compare its actual video with the original request's video or private snapshot. A matching caption alone is insufficient. After that comparison, explicitly supply both options:

```sh
uv run tiktok-publish reconcile \
  --account caribbean --request-id caribbean-2026-10-06-001 \
  --post-url https://www.tiktok.com/@caribbeanawesome/video/EXACT_ID \
  --confirm-request-video
```

`--confirm-request-video` is the operator's assertion that they compared the actual video. The adapter independently checks that exact ID's author, full caption, persisted audience and absence of review; Everyone additionally requires guest playback evidence. The supplied URL is saved only after all checks pass. A mismatch or review keeps `uncertain` and the previous URL unchanged. A saved post binding cannot be replaced by a different URL. The CLI cannot independently compare uploaded/transcoded video bytes, so this manual assertion is an explicit human step, not inferred proof. Preserve the journal and diagnostics and do not invent another request ID to bypass uncertainty.

State directories have mode 0700 and private files 0600. Profiles, fingerprints, SQLite (including WAL/sidecars), snapshots and screenshots belong in `.local/` and are excluded from Git. Captions, cookies, passwords, storage state and full DOM are not logged. Screenshots may contain private information. After a terminal request is resolved, delete only its copied media and `diagnostics/` if desired; retain the SQLite journal and account profile for idempotency. Remove the whole state directory only when intentionally abandoning all stored bindings and duplicate protection. Keep backups of the journal before maintenance.

### Verification

```sh
uv run pytest
TIKTOK_AUTOMATION_BROWSER_TESTS=1 uv run pytest tests/test_inbox_browser.py tests/test_posting_browser.py
```

The second command reads and sends direct messages in the real browser, against an invented page.

The controlled browser tests use a new disposable Camoufox profile and local HTML; they make no real TikTok post. These checks cover one-line JSON, strict metadata, byte snapshots, interprocess locks, alias binding, request conflicts including AI/cover settings, failed retry, cached results without media, uncertainty, crash recovery, cancellable login input and no second Post. Controlled DOM checks cover caption preservation, audience reads, AI toggle, causal success-link and publish-response confirmation, a competing identical-caption post, exact row audience scope, delayed upload readiness, and delayed loading of the exact known post ID. The live publication and same-request reconciliation described above passed on macOS. The Linux runtime remains a separate gate.
