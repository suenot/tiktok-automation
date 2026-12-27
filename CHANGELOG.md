# Changelog

All notable changes to this project are documented here. The format follows Keep a Changelog, and versions follow Semantic Versioning.

## [Unreleased]

## [0.4.0] - 2026-12-27

### Added

- Posts in `tiktok-automation`: a photo, a carousel of 2 to 35 photos or a video, with a description, an audience (everyone, friends, only you) and TikTok's AI label, from the command line (`publish`, also with `--dry-run`) and through the local service (`GET /publishing`, `POST` and `GET /accounts/{account}/posts`). One click for each request ID; a request whose outcome is unknown is never sent again. At most 5 posts a day unless `TIKTOK_AUTOMATION_DAILY_POSTS` says otherwise.

### Fixed

- Hashtags of `tiktok-publish` were published as plain text, not as links. Each one is now chosen from TikTok Studio's list, and a hashtag that Studio does not offer stops the command before Post.
- `tiktok-publish --privacy friends` stopped with `PRIVACY_UNAVAILABLE`, because TikTok Studio now explains that choice in a second line.
- A message or caption line that begins with a character outside ASCII (Cyrillic, an emoji) keeps its order. The editor leaves the caret in front of such a character, so the rest of the line came before it.
- `tiktok-publish` answers the question "Continue to post?", which TikTok Studio can ask while it still checks the video. So far this is known from Studio's code only.

### Changed

- `tiktok-publish` types captions and does not touch the clipboard any more.
- The shared core is inbox-automation 0.4.0.

## [0.3.2] - 2026-12-25

### Fixed

- One conversation that cannot be read no longer drops the events of all those after it. The service opens the mailbox again and repeats the read; if it fails again, only the newest message of that conversation is reported.
- Deleting one of the newest conversations no longer reports an old one as new.
- On a busy account, up to 100 conversations with news at one look are reported. Before, it was 20, and the rest went by without an event.
- When a message left and the journal could not be written after that (a full disk), `send` ends with exit code 4 (`SUBMISSION_UNCERTAIN`). Before, it was 3, which means that nothing was sent.

### Changed

- The shared core is inbox-automation 0.3.4. The README says that Linux also needs `xvfb`.

## [0.3.1] - 2026-12-24

### Fixed

- Ctrl+C during `tiktok-automation send`: once the message may have left, the exit code is 4. Before, it was 3, which means that nothing was sent.
- The README says when a repeated `--request-id` is tried again, and its commands work as written after `uv sync`.

## [0.3.0] - 2026-12-24

### Fixed

- Enter the caption through real input instead of dispatching a fabricated `paste` event into the editor. The old path built an `Event("paste")` carrying a plain object in place of a `DataTransfer`; a page sees such an event as `isTrusted: false`, so every publish marked itself as automated.

### Added

- Direct messages. The new command `tiktok-automation` signs in, lists conversations, groups and message requests, reads and sends messages, and serves them to an inbox application over a local HTTP API with new-message events. It is built on [inbox-automation](https://github.com/suenot/inbox-automation), the core shared with linkedin-automation, x-automation, instagram-automation and pinterest-automation, so the API is the same. Reading leaves a conversation unread on TikTok; sending marks it as read. Not yet checked with real conversations or a real send; see Limits in the README.
- `human.type_message`: types a chat message key by key and never presses Enter, which sends on TikTok with any modifier.
- `human` module for input that leaves the trace a person leaves: an eased approach to a control, a pause before pressing, typing with a varying interval, and a real clipboard paste. Measured against the alternatives, `fill` delivers 49 characters with no keystrokes, `execCommand("insertText")` the same without even a `beforeinput`, and `type(delay=55)` leaves 0–3 ms between keystrokes against this module's 42–186 ms.
- `human.enter_text` decides by the text, not by habit. Text a person would not retype from memory (long, multi-line or outside ASCII) is pasted through the system clipboard, because nobody composes a caption in an upload form and a real paste is the only way to produce the paste event a browser raises for a person. Short single-line ASCII, such as a title or a link, is typed. `allow_clipboard=False` forces typing for a caller that must not touch the clipboard. The clipboard is shared with the person at the machine and with every other agent on it, so it is re-read immediately before the paste key and the paste is abandoned if it is no longer ours; the previous text is restored only if the clipboard still holds ours. The text is read back from the control afterwards, and a control that did not receive it is cleared and typed into.
- Test that fails the build if any module dispatches a browser event again.

## [0.2.1] - 2026-10-08

### Fixed

- Wait for a large upload to enable Post before treating the pre-submit check as failed.
- Scope the persisted audience to the live post row containing exactly the known video link, and reject an unrelated audience control below it.
- Use the single item ID from the observed response to this Post's publish request when Studio redirects without a personal success dialog; independently verify the exact post, caption, audience, review state, and guest playback. Save only sanitized response diagnostics.

## [0.2.0] - 2026-10-07

### Added

- Import only live, unpartitioned TikTok cookies from a read-only Firefox SQLite snapshot into a fresh persistent Camoufox profile, then verify the explicitly requested username before binding it.
- Visible `accept-ui` rehearsal with private media snapshots and the same account, caption, audience, AI and cover checks as publishing, without Post or a request journal entry.
- Cookie-free Camoufox fallback for public post verification when an unauthenticated HTTP request receives TikTok's JavaScript challenge.

### Fixed

- Keep waiting for this Post's personal success link when Studio redirects before displaying the success dialog; preserve uncertain results when no causal link is available.
- Preserve host-only cookie and path scope when importing Firefox cookies through Playwright.
- Support observed TikTok Profile, Draft description, cover, audience and AI controls, dismiss editor onboarding, and handle the one-time AI confirmation.
- Enter Draft captions through the editor's paste event and read their exact plain-text blocks so later editor renders cannot restore the filename or lose characters.
- Allow only space/tab/newline rendering changes when verifying published captions, while preserving the exact caption check in the editor.
- Reject audience controls from a container that also contains another post ID.

## [0.1.1] - 2026-10-06

### Fixed

- Pin metadata-automation `0.2.0` to accept complete schema `2.0.0` envelopes with ten platforms, including Pinterest, while preserving `1.0.0` support and exact TikTok captions.

## [0.1.0] - 2026-10-06

### Added

- Reusable `tiktok-publish` CLI with visible login, persistent account profiles, account listing, video publishing, local status and explicit read-only post reconciliation.
- Explicit manual reconciliation of an uncertain request without a saved URL using `--post-url` and `--confirm-request-video`, followed by independent identity/visibility checks.
- Exact caption/full pinned metadata validation, required audience, optional AI-generated label and cover, private immutable media snapshots and process locks.
- SQLite idempotency journal with a durable one-click submission boundary, crash recovery and explicit uncertain results for review or unconfirmed visibility.
- Conservative TikTok Studio adapter using observed accessible control names, exact post identity checks and persisted audience confirmation.
- Python 3.12 packaging, pinned dependencies, lockfile and controlled contract/browser checks. Live Camoufox publication acceptance remains outstanding.

### Fixed

- Require a personal success link causally connected to the current Post; never infer an uploaded item from list differences or a matching caption, and never mutate a submitted post's privacy.
- Wait for the exact known post URL after asynchronous Posts loading during confirmation and reconciliation.
- Make manual-login stdin waiting cancellable on macOS/Linux so a timeout cannot wait on a blocked input thread.
