"""An invented TikTok Studio: the upload form with the habits of the real description field that a caption has to survive."""

import json

ME, HANDLE, POSTED = "100", "max", "7000000000000000001"
OWNER = "/tiktokstudio/api/web/user"

HTML = r"""<!doctype html><html lang="en"><meta charset="utf-8"><body>
<input type="file" multiple onchange="take([...this.files])">
<div id="form" hidden>
  <div id="editor" class="public-DraftEditor-content" contenteditable="true" role="combobox" style="white-space:pre-wrap;min-height:60px"></div>
  <div class="mention-list-popover"></div>
  <button role="combobox" id="audience" onclick="options.hidden = false">Everyone</button>
  <div id="options" hidden>
    <div role="option">Everyone</div><div role="option">Friends<br>Followers you follow back</div><div role="option">Only you</div>
  </div>
  <button role="switch" aria-label="AI-generated content" aria-checked="false" onclick="label(this)">AI</button>
  <p id="labeled" hidden>Creator labeled as AI-generated</p>
  <button id="agree" hidden onclick="this.hidden = true; ai.setAttribute('aria-checked', 'true'); labeled.hidden = false">Turn on</button>
  <label><input type="radio" checked>Now</label>
  <button id="post" disabled onclick="ask()">Post</button>
  <button onclick="sure.hidden = false">Discard</button><button id="sure" hidden onclick="form.remove()">Discard edits</button>
  <div role="dialog" id="wait" hidden><p>Continue to post?</p><button>Cancel</button><button onclick="wait.hidden = true; send()">Post now</button></div>
</div>
<script>
const mode = 'plain', ai = document.querySelector('[role=switch]'), list = document.querySelector('.mention-list-popover');
const block = text => Object.assign(document.createElement('div'), {innerHTML: '<br>'}, text ? {textContent: text} : {});
const add = (text, after) => { const e = block(text); e.dataset.block = 'true'; after ? after.after(e) : editor.append(e); return e };
let files = [], wasEmpty = false;
fetch('/tiktokstudio/api/web/user');

function take(chosen) {
  files = chosen.map(file => file.name);
  form.hidden = false;
  add(files[0].endsWith('.mp4') ? files[0].split('.')[0] : '');
  setTimeout(() => post.disabled = mode === 'stuck', 300);
}
function caret() {
  const s = getSelection(), node = s.anchorNode, here = node && (node.nodeType === 3 ? node.parentElement : node).closest('[data-block]');
  if (!here) return null;
  const r = document.createRange();
  r.setStart(here, 0); r.setEnd(node, s.anchorOffset);
  return [here, r.toString()];
}
function put(node, offset) { getSelection().collapse(node, offset) }

// The list opens when the caret stands behind a hashtag that is not chosen yet.
document.addEventListener('selectionchange', () => {
  const at = caret(), tag = at && at[1].match(/(?:^|[^\p{L}\p{N}_])(#[\p{L}\p{N}_]+)$/u);
  const inside = at && [...at[0].querySelectorAll('.mention')].some(e => {
    const r = document.createRange(); r.setStart(at[0], 0); r.setEndAfter(e); return r.toString().length === at[1].length });
  list.replaceChildren();
  if (!tag || inside || mode === 'untagged') return;
  for (const name of [tag[1] + 'x', tag[1]]) {
    const e = document.createElement('div');
    e.setAttribute('role', 'option'); e.textContent = name; e.className = list.childElementCount ? '' : 'focused';
    list.append(e);
  }
});
editor.addEventListener('keydown', event => {
  const on = list.querySelector('.focused');
  if (event.key === 'ArrowDown' && on && !event.metaKey) {
    event.preventDefault();
    if (on.nextSibling) { on.className = ''; on.nextSibling.className = 'focused' }
  } else if (event.key === 'Escape') list.replaceChildren();
  else if (event.key === 'Enter') {
    event.preventDefault();
    if (on) choose(on.textContent); else put(add('', caret()[0]), 0);
  }
});
function choose(name) {
  const s = getSelection(), node = s.anchorNode, end = s.anchorOffset, start = node.data.lastIndexOf('#', end - 1);
  const rest = node.data.slice(end), e = Object.assign(document.createElement('span'), {className: 'mention', textContent: name});
  const after = document.createTextNode(rest || (e.nextSibling || node.nextSibling ? '' : ' '));
  node.data = node.data.slice(0, start);
  node.after(e, after);
  list.replaceChildren();
  put(after, rest ? 0 : after.length);
}
// The caret stays in front of what is inserted into an empty line, and a whole line inserted there ends the page.
editor.addEventListener('beforeinput', () => { const at = caret(); wasEmpty = !at || !at[0].textContent });
editor.addEventListener('input', event => {
  if (!editor.querySelector('[data-block]')) { editor.replaceChildren(); put(add(''), 0); return }
  if (!wasEmpty || !event.data || /^[\x20-\x7e]$/.test(event.data)) return;
  if ([...event.data].length > 1) document.body.replaceChildren('Something went wrong'); else put(caret()[0], 0);
});
for (const e of document.querySelectorAll('#options > *')) e.onclick = () => { audience.textContent = e.innerText.split('\n')[0]; options.hidden = true };
function label(e) {
  if (e.getAttribute('aria-checked') === 'true') { e.setAttribute('aria-checked', 'false'); labeled.hidden = true } else agree.hidden = false;
}
function ask() { if (mode === 'asks') wait.hidden = false; else if (mode !== 'silent') send() }
function send() {
  fetch('/tiktok/web/project/post/v1/?aid=1', {method: 'POST', body: JSON.stringify({
    text: [...editor.children].map(e => e.textContent).join('\n'), tags: [...editor.querySelectorAll('.mention')].map(e => e.textContent),
    audience: audience.textContent, ai: ai.getAttribute('aria-checked') === 'true', files})});
}
</script></body></html>"""


def posted(item=POSTED, code=0):
    return 200, json.dumps({"status_code": 0, "single_post_resp_list": [{"status_code": code, "item_id": item}]})
