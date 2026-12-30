// The song on a phone's lock screen, like a music app's. Phones show that card only for a page that plays
// sound, so the page plays a track nobody can hear. It starts by itself once music plays: at the first tap, as browsers want, or
// before that where they allow it, as Chrome does for an app on the home screen. It ends when another app takes over, or after
// half an hour without music, to spare the battery. Only the setting turns it off. In a browser it belongs to
// the now-playing page; the installed app has it on every page, always with what plays now. A phone always
// puts a pause button on the card: for someone signed in it mutes and unmutes the microphone, for others it
// ends the card.
// lockscreen(now, gone): what the receiver said last, and whether it is gone.
// lockscreen.follow(): for the other pages, which do not ask the receiver all the time.
// Pages have "access", whether someone signed in. The now-playing page's say(text) shows a message for a few seconds.
const lockscreen = (() => {
  const said = document.getElementById("said"), session = navigator.mediaSession;
  if (!session || !window.MediaMetadata || !matchMedia("(pointer: coarse)").matches) return Object.assign(() => {}, { on: () => false, follow: () => {} });
  const QUIET = 30 * 60000, app = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  // Whether this phone was told how it works; once is enough. A browser may refuse to keep it.
  const told = () => { try { const was = localStorage.getItem("lockscreen"); localStorage.setItem("lockscreen", "on"); return !!was; } catch (e) { return false; } };
  // Not on a screen kept awake (?awake), such as a TV: it has no use for it, and it could stop the TV's own sound.
  const awake = new URLSearchParams(location.search).has("awake");
  let tried = false, starting = false;
  let audio = null, shown = null, key = "", music = Date.now(), news = "", newsTimer, asking = false;
  const on = () => !!audio && !audio.paused;
  // 20 seconds (a phone wants more than 5) of a 25 Hz tone far below hearing: browsers may pause a page that is quite silent.
  function track() {
    const rate = 8000, n = rate * 20, data = new DataView(new ArrayBuffer(44 + n * 2)), word = (at, s) => [...s].forEach((c, i) => data.setUint8(at + i, c.charCodeAt()));
    word(0, "RIFF"); data.setUint32(4, 36 + n * 2, true); word(8, "WAVEfmt "); data.setUint32(16, 16, true); data.setUint16(20, 1, true); data.setUint16(22, 1, true);
    data.setUint32(24, rate, true); data.setUint32(28, rate * 2, true); data.setUint16(32, 2, true); data.setUint16(34, 16, true); word(36, "data"); data.setUint32(40, n * 2, true);
    for (let i = 0; i < n; i++) data.setInt16(44 + i * 2, Math.round(20 * Math.sin(2 * Math.PI * 25 * i / rate)), true);
    const bytes = new Uint8Array(data.buffer); let text = "";
    for (let i = 0; i < bytes.length; i += 8192) text += String.fromCharCode(...bytes.subarray(i, i + 8192));
    return "data:audio/wav;base64," + btoa(text);
  }
  function draw() {
    if (audio) session.playbackState = on() ? "playing" : "paused";
  }
  function put() {
    if (!audio || !shown) return;
    const now = JSON.stringify([news, shown.title, shown.artist, shown.album, shown.cover, shown.muted]);
    if (now !== key) {
      key = now;
      const src = new URL(shown.muted ? "/icon-muted.png" : shown.cover || "/icon-512.png", location.href).href;
      session.metadata = new MediaMetadata({ title: news || shown.title, artist: !news && shown.artist || "GrooveSignal", album: shown.album, artwork: [{ src, sizes: shown.cover && !shown.muted ? "256x256" : "512x512" }] });
    }
    try {  // where the song is, or no end when that is not known
      session.setPositionState(shown.length ? { duration: shown.length, position: Math.min(shown.length, Math.max(0, shown.position)), playbackRate: 1 } : { duration: Infinity });
    } catch (e) { /* the card then shows no position */ }
  }
  function tell(text) {
    news = text; put(); clearTimeout(newsTimer); newsTimer = setTimeout(() => { news = ""; put(); }, 5000);
  }
  // The sound goes on while muted: a phone soon stops a page without any, and then the button could not unmute. A phone that
  // shows "play" after a press sends that for the next one.
  const pause = () => { if (access.signed_in) { draw(); press(); } else audio.pause(); };
  // It first asks how the microphone is: a phone may have slept through a change.
  async function press() {
    if (asking) return;  // a second press waits for the first
    asking = true; tell("One moment\u2026");
    try {
      const { microphone } = await call("GET", "/page/now"), to = microphone === "muted" ? "unmute" : "mute";
      if (!microphone || microphone === "offline") tell("The microphone is offline");
      else if (microphone === "hard_muted") tell("Muted on the microphone itself");
      else {
        await call("POST", `/page/settings/${to}`);
        tell(`Microphone ${to}d`); update(await call("GET", "/page/now"));
      }
    } catch (e) { tell(e.status === 401 ? "Sign in on the page first" : e.status === 409 ? "Muted on the microphone itself" : "The microphone didn't answer"); }
    asking = false;
  }
  const play = () => on() ? pause() : start();
  async function start() {
    if (!audio) {
      audio = new Audio(track()); audio.loop = true;
      audio.onplay = () => { taken(false); draw(); }; audio.onpause = () => { taken(true); draw(); };
      for (const [name, act] of [["play", play], ["pause", pause], ["stop", () => audio.pause()]]) try { session.setActionHandler(name, act); } catch (e) { /* not on this phone */ }
    }
    music = Date.now();
    try { await audio.play(); } catch (e) { return false; }
    key = ""; put();
    return true;
  }
  function end() {  // off the lock screen at once, not left there as paused
    if (!audio) return;
    audio.onplay = audio.onpause = null; audio.pause(); audio.removeAttribute("src"); audio.load(); audio = null;
    session.metadata = null; session.playbackState = "none"; key = ""; draw();
  }
  // By itself only once: when another app took over, it keeps its place until someone taps the page, also on the app's other
  // pages: each of them starts the card again, as the sound goes with the page.
  function taken(to) {
    try { if (to !== undefined) sessionStorage.setItem("lockscreen", to ? "taken" : ""); return sessionStorage.getItem("lockscreen") === "taken"; } catch (e) { return false; }
  }
  async function begin(tapped) {
    if (awake || starting || on() || !shown || !shown.allowed || !shown.playing || document.hidden || !tapped && (tried || taken())) return;
    starting = tried = true;
    const ok = await start();
    starting = false;
    if (!said) return;
    if (!ok) { if (!tapped) say("Tap to show the song on your lock screen."); return; }
    said.hidden = true;
    if (!told()) say(access.signed_in ? "Lock your phone to see the song. Pause mutes the microphone." : `Lock your phone to see the song. Keep ${app ? "the app" : "this page"} open.`);
  }
  // touchend too: an iPhone does not send every tap as a click.
  for (const kind of ["touchend", "click"]) document.addEventListener(kind, e => { if (!e.target.closest("a, button")) begin(true); });
  addEventListener("pagehide", () => { end(); tried = false; });
  function update(now, gone) {
    if (!now) return;
    const muted = !gone && ["muted", "hard_muted"].includes(now.microphone), song = !gone && !muted && (now.playing ? now : now.probably);
    const place = song && now.playing && !now.listening && !now.quiet && now.length && now.position != null;
    shown = { playing: !!song, muted, allowed: now.lockscreen, artist: song && song.artist, album: song ? song.album || "" : "", cover: song && (song.saved_cover || song.cover),
      title: song ? song.title || "Unknown song" : gone ? "Can't reach the receiver" : muted ? "Microphone muted" : now.microphone === "offline" ? "Microphone not connected"
        : now.spinning ? "Your record is still spinning" : now.listening ? "Listening\u2026" : "Waiting for music", ...place ? { length: now.length, position: now.position } : {} };
    if (song) music = Date.now();
    if (!now.lockscreen) { tried = false; taken(false); if (audio) { end(); if (said) said.hidden = true; } }
    if (on() && Date.now() - music > QUIET) { end(); tried = false; }  // back with the music, if someone is looking
    put(); begin();
  }
  function follow() {
    if (!app) return;  // in a browser, a tap here should not stop the phone's own music
    let live, last = null;
    const mine = { ...contact, since: 0, tried: 0 };  // the timeline has its own count
    const take = now => { last = now; mine.answered(); update(now); };
    const listen = () => { live = new EventSource("/page/events"); live.addEventListener("now", e => take(JSON.parse(e.data))); };
    const ask = () => {  // the live link can miss that "playing" ends
      if (live.readyState === EventSource.CLOSED) listen();
      asks("/page/now").then(async r => { const now = await r.json(); if (r.ok) take(now); }).catch(() => { if (mine.failed()) update(last, true); });
    };
    listen(); ask(); setInterval(ask, 15000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) ask(); });
  }
  return Object.assign(update, { on, follow });
})();
