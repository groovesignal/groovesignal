// Small helpers that the pages share.
"use strict";
const $ = id => document.getElementById(id);
// Samsung's TVs of 2022 have a browser from before this.
if (!Element.prototype.replaceChildren) Element.prototype.replaceChildren = function (...children) { this.textContent = ""; this.append(...children); };
// Titles come from Shazam and MusicBrainz: always set as text, never as HTML.
function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k in e ? e[k] = v : e.setAttribute(k, v);
  e.append(...children.filter(c => c !== null && c !== undefined));
  return e;
}
const SVG = "http://www.w3.org/2000/svg";
function svg(tag, attrs, ...children) {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  e.append(...children);
  return e;
}
async function call(method, path, body) {
  const r = await fetch(path, { method, body: body instanceof Blob ? body : body && JSON.stringify(body), credentials: "same-origin" });
  let data = {};
  try { data = await r.json(); } catch (e) { /* no body */ }
  if (!r.ok) throw Object.assign(new Error(data.error || `error ${r.status}`), { status: r.status, answer: data });
  return data;
}

// A question that is given up after 10 seconds. AbortSignal.timeout does the same, but not on TVs from before 2024.
function asks(path) {
  const stop = new AbortController();
  setTimeout(() => stop.abort(), 10000);
  return fetch(path, { signal: stop.signal });
}

// Whether a bar with Undo is pointed at or reached with the keyboard. Samsung's TVs of 2022 do not know :focus-visible.
function inUse(bar) {
  try { return bar.matches(":hover") || !!bar.querySelector(":focus-visible"); } catch (e) { return false; }
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
// A copy someone owns, {kind, sides}: how many songs are on each side. A CD or a stream has none, or one.
const copyName = c => c.kind !== "record" ? DISCS[c.kind][1] : c.sides.length > 2 ? `${Math.ceil(c.sides.length / 2)}\u00a0LP` : "LP";
const sideName = n => String.fromCharCode(65 + n), perSide = c => c.sides.map((n, i) => `${sideName(i)}\u00a0${n}`).join(" \u00b7 "),
  aloud = c => c.sides.map((n, i) => `Side ${sideName(i)}, ${plural(n, "song")}`).join("; ");
const songsOn = c => c.sides.reduce((sum, n) => sum + n, 0);
// One of the covers to choose from: which edition of the album has it.
const editionName = c => c.id === "album" ? "MusicBrainz's pick" : [(c.date || "").slice(0, 4), c.country, c.format].filter(Boolean).join(" ") || "Edition";

// Someone's own picture of a sleeve: asks for one, and gives the middle of it as a small JPEG. A browser asks only right after a press.
function ownPicture(then, wrong) {
  // Asked for pictures alone, Android shows only its photo picker; with another kind of file too, one can also go through the files.
  const file = Object.assign(document.createElement("input"), { type: "file", accept: "image/*,application/octet-stream" }), img = new Image();
  file.onchange = () => {
    if (!file.files[0]) return;
    img.onload = () => {
      const side = Math.min(img.naturalWidth, img.naturalHeight), size = Math.min(side, 1000), canvas = Object.assign(document.createElement("canvas"), { width: size, height: size }), pen = canvas.getContext("2d");
      pen.fillStyle = "#fff"; pen.fillRect(0, 0, size, size);  // behind one with see-through parts
      pen.imageSmoothingQuality = "high";
      pen.drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, size, size);
      canvas.toBlob(blob => blob ? then(blob) : wrong(), "image/jpeg", 0.85);
    };
    img.onerror = wrong;
    const reader = new FileReader();  // the pages may show data: but not blob:
    reader.onload = () => { img.src = reader.result; };
    reader.onerror = wrong;
    reader.readAsDataURL(file.files[0]);
  };
  file.click();
}
const UNREADABLE = "This browser can't read that picture. Try a JPEG or PNG.";
const MIDDLE = "Your own picture is cut to a square around its middle.";

// The microphone, on the timeline and the now-playing page: "unmuted", "muted", "hard_muted", "offline", or null when not
// known. A mute set with its own button can only be lifted there: the settings page, where the button leads then, says so.
function micButton(microphone, signedIn, text) {  // text: what went wrong
  const b = $("mic"), hard = microphone === "hard_muted", muted = hard || microphone === "muted";
  b.hidden = !signedIn || !microphone || microphone === "offline";
  b.classList.toggle("muted", muted); b.classList.toggle("failed", Boolean(text));  // in words, also on a phone
  b.lastElementChild.textContent = text || (hard ? "Muted" : muted ? "Unmute" : "Mute");
  b.title = hard ? "Muted on the microphone" : `${muted ? "Unmute" : "Mute"} the microphone`;
  b.setAttribute("aria-label", text || b.title);
}
// Why nothing can play, and what to do about it. One that is just "muted" can be unmuted on the page.
const MIC_TROUBLE = {
  offline: ["Microphone not connected", "Check its power and Wi-Fi."],
  hard_muted: ["Microphone muted", "Press the button on the microphone to unmute."],
};
const mutedWhy = minutes => minutes ? `No song recognized for ${plural(minutes, "minute")}. ` : "";  // by itself

// Whether the receiver is gone, on the same two pages, which ask it every 15 seconds. Gone is no answer to three tries, about
// 45 seconds, so no restart. A pause between two tries means that the screen slept: that starts anew, as its network may need
// a moment too.
const contact = {
  since: 0, tried: 0,  // since when no try got an answer, or 0; the last try
  answered() { this.since = 0; },
  failed() {  // returns whether it is gone
    const now = Date.now();
    if (!this.since || now - this.tried > 40000) this.since = now;
    this.tried = now;
    return now - this.since > 28000;
  },
  woke() { this.tried = Date.now(); this.since = this.tried - 41000; },  // gone before the screen slept: one try tells
};
