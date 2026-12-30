// GrooveSignal's own record labels, for the record that turns on the now-playing page while there is no cover.
// A different one each time the record appears, and every few minutes while it stays; with the
// microphone muted a crossed-out one, on a record that slows down and stops, and gets going again after. Also
// on the record behind a cover, in the cover's colors, where each album keeps its own. Drawn here, letters
// too: the O's of GROOVE are records.
// recordLabel(host, visible, muted): puts one in host, and its glow colors on the page as --glow and --glow2, and a pale
// one for the title as --tint.
// albumLabel(key, main, other): the label of the album with this key, as an SVG; main is its cover's [hue, saturation,
// lightness], other another color of the cover or null.
const { recordLabel, albumLabel } = (() => {
  const STAY = 5 * 60000;
  const OURS = { blue: "#1c4fa3", pink: "#ef9fb4", ink: "#101013", cream: "#f3ead7", teal: "#1d7770", wine: "#7d1b34", sky: "#8fc1e8" };
  const LETTERS = { G: [10, "M8.7 1.6A5 5 0 1 0 10 5.3H5.8"], R: [6.4, "M0 10V0H3.4A2.9 2.9 0 0 1 3.4 5.8H0M3.2 5.8 6.4 10"], O: [10, "M5 0A5 5 0 1 0 5 10 5 5 0 1 0 5 0ZM5 4.99V5.01"],
    V: [8.4, "M0 0 4.2 10 8.4 0"], E: [5.4, "M5.4 0H0V10H5.4M0 5H4.8"], L: [5, "M0 0V10H5"], A: [8.4, "M0 10 4.2 0 8.4 10M1.5 6.7H6.9"],
    S: [6, "M6 2A2.8 2.5 0 0 0 3.1 0 2.6 2.5 0 0 0 3.1 5H3.2A2.7 2.5 0 0 1 3.2 10 3.1 2.6 0 0 1 0 8"], I: [0, "M0 0V10"], N: [7, "M0 10V0L7 10V0"] };
  const letter = (c, place) => `<path d="${LETTERS[c][1]}" transform="${place}"${c === "O" ? ' stroke-linecap="round"' : ""}/>`;
  const pen = (color, inside) => `<g fill="none" stroke="${color}" stroke-width="1.9" stroke-linecap="square">${inside}</g>`;
  function word(text, x, y, size, color) {  // x: its middle, y: its top
    let at = -[...text].reduce((n, c) => n + LETTERS[c][0] + 2.5, -2.5) / 2;
    return pen(color, `<g transform="translate(${x} ${y}) scale(${size / 10})">${[...text].map(c => { const g = letter(c, `translate(${at} 0)`); at += LETTERS[c][0] + 2.5; return g; }).join("")}</g>`);
  }
  function around(text, r, size, color, from) {  // along a circle, from this angle on
    const k = size / 10;
    return pen(color, [...text].map(c => {
      const turn = (LETTERS[c][0] + 4) * k / r * 180 / Math.PI, mid = from + turn / 2;
      from += turn;
      return letter(c, `rotate(${mid}) translate(${-LETTERS[c][0] * k / 2} ${-r - size / 2}) scale(${k})`);
    }).join(""));
  }
  const small = (text, x, y, color, size = 4.8) => `<text x="${x}" y="${y}" fill="${color}" font-size="${size}">${text}</text>`;
  const mic = (y, k, color) => `<g transform="translate(0 ${y}) scale(${k})" fill="none" stroke="${color}" stroke-width="3.4" stroke-linecap="round"><rect x="-7" y="-21" width="14" height="25" rx="7" fill="${color}" stroke="none"/><path d="M-13.5-3.5a13.5 13.5 0 0 0 27 0M0 10V18M-6.5 18H6.5"/></g>`;
  const rim = color => `<circle r="45.5" fill="none" stroke="${color}" stroke-width="1.6"/>`;
  // The six, each [paper, two glows, what is printed on it]
  const labels = ({ blue, pink, ink, cream, teal, wine, sky }) => {
    const levels = [5, 9, 14, 11, 20, 26, 17, 29, 22, 31, 18, 24, 12, 8, 5].map((h, i) => `<rect x="${-41.8 + i * 5.72}" y="${-6.5 - h}" width="3.6" height="${h}" fill="${[ink, blue, cream][i % 3]}"/>`).join("");
    const waves = [[52, blue], [43, cream], [36, pink], [27, cream], [21, ink], [12, cream]].map(([r, color]) => `<circle cy="47" r="${r}" fill="${color}"/>`).join("");
    return [
      [blue, "hsl(217 65% 24%)", "hsl(344 40% 19%)", rim(pink) + word("GROOVE", 0, -23, 11.4, cream) + word("SIGNAL", 0, 11, 11.4, cream) + small("33\u2153", -29, 1.8, pink, 5) + small("MONO", 29, 1.8, pink, 5) + small("SIDE A", 0, 33, pink)],
      [cream, "hsl(344 42% 25%)", "hsl(217 65% 22%)", waves + word("GROOVESIGNAL", 0, -28, 6.7, ink) + small("33\u2153 RPM", 0, -12, blue, 4.6)],
      [sky, "hsl(206 50% 27%)", "hsl(217 65% 20%)", levels + word("GROOVE", 0, 8, 9.6, ink) + word("SIGNAL", 0, 23, 9.6, ink)],
      [pink, "hsl(344 48% 27%)", "hsl(217 60% 20%)", `<path d="${LETTERS.G[1]}" transform="translate(-22 -21) scale(7.4)" fill="none" stroke="${ink}" stroke-width="2.1"/>` + word("GROOVESIGNAL", 0, -36, 4.9, ink)],
      [teal, "hsl(175 60% 18%)", "hsl(344 40% 20%)", `<circle cx="27" cy="-23" r="19.5" fill="${cream}"/><path d="M-50 50V6A44 44 0 0 1-6 50Z" fill="${ink}"/><path d="M50 50H6V24H50Z" fill="${pink}"/>` + word("GROOVE", -16, -27, 6.4, cream) + word("SIGNAL", -20, -16.5, 6.4, cream) + small("SIDE A", 19.5, 35, ink, 4.6)],
      [wine, "hsl(344 60% 23%)", "hsl(206 45% 20%)", `<circle r="25" fill="${pink}"/>` + around("GROOVESIGNAL", 37.5, 8.1, cream, -83) + around("GROOVESIGNAL", 37.5, 8.1, cream, 97) + mic(-12.6, .36, wine) + small("MONO", 0, 15, wine, 5)]];
  };
  const LABELS = labels(OURS), { blue, pink, cream } = OURS;
  const slash = (color, width) => `<path d="M-11.8-34.4 11.8-10.8" stroke="${color}" stroke-width="${width}" stroke-linecap="round"/>`;
  const MUTED = [blue, "hsl(217 55% 18%)", "hsl(220 12% 11%)", rim(pink) + mic(-22, .62, pink) + slash(blue, 6.2) + slash(cream, 2.5) + small("MUTED", 0, 20, cream, 9.5) + small("GROOVESIGNAL", 0, 30, pink)];
  // The turning itself is the page's CSS; here only slowing down and starting, with the speed even all the way.
  const SPEED = 120, SLOW = 3500, START = 2000;  // degrees a second, as "spin" in the page; milliseconds
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const angle = host => { const m = new DOMMatrix(getComputedStyle(host).transform); return Math.atan2(m.b, m.a) * 180 / Math.PI; };
  let move = null;  // the change of speed going on: { run, from, to } with its two speeds
  // From the speed it has now to another, evenly, so also when someone changes their mind halfway. Returns where it ends.
  function change(host, to) {
    const old = move, part = old ? Math.min(1, old.run.currentTime / old.time) : 1;
    const from = old ? old.from + (old.to - old.from) * part : SPEED - to, at = angle(host);
    const time = Math.max(1, (to ? START : SLOW) * Math.abs(to - from) / SPEED), by = (from + to) / 2000 * time, slope = by ? from / 1000 * time / by : 1;
    const run = host.animate([{ transform: `rotate(${at}deg)` }, { transform: `rotate(${at + by}deg)` }],
      { duration: time, fill: "forwards", easing: `cubic-bezier(.3333, ${slope / 3}, .6667, ${(1 + slope) / 3})` });
    const mine = move = { run, from, to, time };
    if (old) old.run.cancel();
    host.classList.add("stopped");
    if (to) run.onfinish = () => {
      if (move !== mine) return;
      host.style.animationDelay = `${-((at + by + 720) % 360) / SPEED}s`;  // the page's turning goes on from here
      host.classList.remove("stopped"); run.cancel(); move = null;
    };
    return at + by;
  }
  const svg = (paper, print, turned) => `<svg viewBox="-50 -50 100 100" aria-hidden="true"><circle r="50" fill="${paper}"/><g transform="rotate(${turned})">${print}</g><circle r="2.5" fill="#08080a" stroke="#0006"/></svg>`;
  function albumLabel(key, [h, s, l], other) {
    const shade = (light, most = 1) => `hsl(${h.toFixed(0)} ${(Math.min(s, most) * 100).toFixed(0)}% ${(light * 100).toFixed(0)}%)`;
    const all = labels({ sky: shade(l), blue: shade(.3), teal: shade(.36), wine: shade(.24), ink: shade(.1, .6), cream: shade(.92, .5), pink: other || shade(.74) });
    let sum = 0x811c9dc5;  // from the key alone, so the same on every screen and at every play
    for (const c of key) sum = Math.imul(sum ^ c.codePointAt(0), 0x01000193) >>> 0;
    const [paper, , , print] = all[(sum >>> 8) % all.length];
    return svg(paper, print, 0);
  }
  let at = Math.floor(Math.random() * LABELS.length), shown = null, there = false, since = 0;
  function recordLabel(host, visible, muted) {
    const appears = visible && !there;
    there = visible;
    if (!visible) return;  // it fades away as it is
    if (!muted && (appears || shown === MUTED || Date.now() - since > STAY)) at = (at + 1) % LABELS.length;
    const next = muted ? MUTED : LABELS[at];
    if (next === shown) return;
    let end = 0;  // the crossed-out label is printed so that it is upright where the record stops
    if (still.matches || !shown) host.classList.toggle("stopped", muted);
    else if (muted) end = change(host, 0);
    else if (shown === MUTED) change(host, SPEED);
    shown = next; since = Date.now();
    const [paper, glow, glow2, print] = next;
    host.innerHTML = svg(paper, print, -end);
    for (const [name, color] of [["--glow", glow], ["--glow2", glow2], ["--tint", glow2.replace(/ .*/, " 40% 82%)")]]) document.documentElement.style.setProperty(name, color);  // not on body: a new cover clears its colors there
  }
  return { recordLabel, albumLabel };
})();
