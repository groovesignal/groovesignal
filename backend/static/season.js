// Seasonal effects on the timeline and the now-playing page (a setting): light snow from December 20 to
// January 1, or to the end of February (another setting), by the clock of the device that shows the page. It falls behind the page, now and then a big flake out of focus
// drifts by in front, and it settles on the covers and cards. Not for those who asked their device for less motion.
// season(on, host, since): on is "winter" when it goes on after January 1, host selects what snow settles on, since(element) says since when (ms), or 0 for no snow on it.
const season = (() => {
  const PILE = 300;  // seconds until all the snow is there
  const main = document.querySelector("main"), still = matchMedia("(prefers-reduced-motion: reduce)");
  const R = (a, b) => a + Math.random() * (b - a), snowing = d => d.getMonth() === 11 ? d.getDate() >= 20 : on === "winter" ? d.getMonth() < 2 : !d.getMonth() && d.getDate() === 1;
  let on = false, host = "", since, running = 0, dark = false, back, front, watcher, flakes = [], W = 0, H = 0, last = 0;
  const canvas = z => { const c = document.createElement("canvas"); c.style.cssText = `position:fixed;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:${z}`; return c; };
  const soft = blur => {  // a round flake, drawn once
    const c = document.createElement("canvas"), g = c.getContext("2d"), f = g.createRadialGradient(32, 32, 0, 32, 32, 32); c.width = c.height = 64;
    f.addColorStop(0, "#fff"); f.addColorStop(blur, "#ffffffd0"); f.addColorStop(1, "#fff0"); g.fillStyle = f; g.fillRect(0, 0, 64, 64); return c;
  };
  const crisp = soft(.45), hazy = soft(.1);
  function flake(y) {
    const near = Math.random() < .1, depth = Math.random(), f = { x: R(-20, W + 20), y, near, sway: R(8, 26), at: R(0, 7), beat: R(.25, .7) };
    return Object.assign(f, near ? { size: R(20, 46), speed: R(60, 95), art: hazy, alpha: R(.16, .3) }
      : { size: 2.5 + depth * 5.5, speed: 16 + depth * 34, art: depth > .4 ? crisp : hazy, alpha: .3 + depth * .55 });
  }
  function size() {
    if (!running) return;
    const D = Math.min(devicePixelRatio || 1, 1.5); W = innerWidth; H = innerHeight;
    for (const c of [back, front]) { c.width = W * D; c.height = H * D; c.getContext("2d").scale(D, D); }
    flakes = Array.from({ length: Math.min(240, Math.max(22, Math.round(W * H / 9500))) }, () => flake(R(-20, H)));
    settle();
  }
  function frame(t) {
    if (!running) return;
    running = requestAnimationFrame(frame);
    if (t - last < 30) return;  // 30 times a second is enough
    const dt = Math.min(.1, (t - last) / 1000), was = dark; last = t;
    dark = document.body.classList.contains("dark");
    if (dark && was) return;  // cleared already
    const [b, f] = [back, front].map(c => c.getContext("2d"));
    b.clearRect(0, 0, W, H); f.clearRect(0, 0, W, H);
    if (dark) return;
    // Dimmer behind text, where a flake looks like a stray dot.
    const text = (document.querySelector(".text") || main).getBoundingClientRect();
    flakes.forEach((s, i) => {
      s.y += s.speed * dt; s.at += s.beat * dt;
      if (s.y > H + 50) s = flakes[i] = flake(R(-60, -30));
      const x = s.x + Math.sin(s.at) * s.sway, away = Math.max(0, text.left - x, x - text.right, text.top - s.y, s.y - text.bottom), g = s.near ? f : b;
      g.globalAlpha = s.alpha * (s.near ? 1 : .35 + .65 * Math.min(1, away / 50));
      g.drawImage(s.art, x - s.size / 2, s.y - s.size / 2, s.size, s.size);
    });
  }
  // The snow on an edge w wide with corners of radius r, at most top high; h (0 to 1) says how much is there.
  function pile(w, r, top, h, seed) {
    const n = Math.ceil(w / 3), up = [], down = [];
    for (let i = 0; i <= n; i++) {
      const x = i / n * w, edge = Math.min(x, w - x), y = edge < r ? r - Math.sqrt(r * r - (r - edge) ** 2) : 0;
      const s = h * top * Math.sqrt(Math.min(1, edge / (r + 26))) * (.62 + .22 * Math.sin(seed + x / 47) + .16 * Math.sin(seed * 2 + x / 19));
      up.push(`${x.toFixed(1)} ${(y - s).toFixed(1)}`); down.unshift(`${x.toFixed(1)} ${(y + h + s * .22).toFixed(1)}`);
    }
    return `M${up.join("L")}L${down.join("L")}Z`;
  }
  // The snow is part of what it lies on, so it scrolls along.
  function settle() {
    if (!running) return;
    for (const e of document.querySelectorAll(host)) {
      const from = since(e), w = e.clientWidth, h = from ? Math.min(1, Math.max(0, (Date.now() - from) / 1000 / PILE)) : 0;
      let cap = e.querySelector(":scope > .snow");
      if (!h || !w) { if (cap) { cap.style.opacity = 0; cap.dataset.key = ""; } continue; }  // between two covers
      const key = [w, h.toFixed(3), from].join();
      if (cap && cap.dataset.key === key) continue;
      if (!cap) {
        cap = document.createElementNS("http://www.w3.org/2000/svg", "svg"); cap.setAttribute("class", "snow"); cap.setAttribute("aria-hidden", "true");
        cap.style.cssText = "position:absolute;left:0;top:0;width:100%;height:1px;overflow:visible;pointer-events:none;z-index:2;transition:opacity 1s";
        cap.innerHTML = '<linearGradient id="snow" x2="0" y2="1"><stop offset="0" stop-color="#fff"/><stop offset=".8" stop-color="#c3cede"/></linearGradient><path fill="url(#snow)"/>';
        e.append(cap);
      }
      cap.dataset.key = key; cap.style.opacity = 1;
      const edge = e.querySelector("img.on") || e;
      cap.lastElementChild.setAttribute("d", pile(w, parseFloat(getComputedStyle(edge).borderTopLeftRadius) || 0, Math.min(26, Math.max(9, e.clientHeight * .045)), h, from / 1000 % 60));
    }
  }
  function check() {
    const go = on && !still.matches && snowing(new Date());
    if (go && !running) {
      back = canvas(0); front = canvas(1); main.before(back); main.after(front);
      watcher = new MutationObserver(settle); watcher.observe(main, { childList: true, subtree: true, attributeFilter: ["class"] });
      running = requestAnimationFrame(frame); size();
    } else if (!go && running) {
      cancelAnimationFrame(running); running = 0; watcher.disconnect(); back.remove(); front.remove();
      document.querySelectorAll(host + " > .snow").forEach(e => e.remove());
    }
    settle();
  }
  addEventListener("resize", size); still.addEventListener("change", check);
  setInterval(check, 5000);  // the snow grows, and a page can stay open past midnight
  return (wanted, selector, from) => { on = wanted; host = selector; since = from; check(); };
})();
