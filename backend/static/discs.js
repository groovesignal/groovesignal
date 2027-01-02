// What an album is shown as, for all pages: a record, a CD, a stream's sound bars, a cassette or a MiniDisc. The last two
// are drawn here, in the colors shades() finds in the album's cover. --play: paused stops them.
"use strict";
const DISCS = { record: ["Records", "Record"], cd: ["CDs", "CD"], stream: ["Streaming", "Stream"], cassette: ["Cassettes", "Cassette"], minidisc: ["MiniDiscs", "MiniDisc"] };

function hsl(r, g, b) {
  r /= 255; g /= 255; b /= 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2, d = max - min;
  if (!d) return [0, 0, l];
  const h = max === r ? ((g - b) / d + 6) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [h * 60, d / (1 - Math.abs(2 * l - 1)), l];
}
function pixels(img, size) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const g = canvas.getContext("2d", { willReadFrequently: true });
  g.drawImage(img, 0, 0, size, size);
  return g.getImageData(0, 0, size, size).data;
}
// A cover's colors, the one with the highest score(color) first. Its pixels go into coarse bins: each color is the average of
// one, and n says how many pixels it has.
function colorBins(img, size, score) {
  const px = pixels(img, size), bins = new Map();
  for (let i = 0; i < px.length; i += 4) {
    const key = (px[i] >> 5) << 6 | (px[i + 1] >> 5) << 3 | px[i + 2] >> 5, bin = bins.get(key) || [0, 0, 0, 0];
    bin[0] += px[i]; bin[1] += px[i + 1]; bin[2] += px[i + 2]; bin[3]++;
    bins.set(key, bin);
  }
  return [...bins.values()].map(([r, g, b, n]) => {
    const rgb = [r / n, g / n, b / n], [h, s, l] = hsl(...rgb), color = { rgb, h, s, l, n };
    return { ...color, score: score(color) };
  }).sort((a, b) => b.score - a.score);
}
// The strongest color of the cover that is clearly another one than its main color, for a stream's bars (such as
// the green garland on a beige cover); null when the cover has just one. Small parts count, like a title.
function accent(img, main) {
  const size = 64, px = pixels(img, size), hues = Array.from({ length: 36 }, () => [0, 0, 0, 0, 0]);
  for (let i = 0; i < px.length; i += 4) {
    const rgb = [px[i], px[i + 1], px[i + 2]], [h, s, l] = hsl(...rgb), vivid = s * (1 - Math.abs(2 * l - 1));
    if (vivid >= .18) [1, ...rgb].forEach((v, k) => hues[Math.floor(h / 10) % 36][k] += v * vivid), hues[Math.floor(h / 10) % 36][4]++;
  }
  let best = null;
  hues.forEach((_, i) => {
    const [w, r, g, b, n] = [35, 36, 37].map(d => hues[(i + d) % 36]).reduce((a, c) => a.map((v, k) => v + c[k]));
    const apart = Math.abs((i * 10 + 5 - main.h + 540) % 360 - 180);
    if (n >= .015 * size * size && (apart >= 50 || main.s < .1) && w > (best ? best.w : 0)) best = { w, c: hsl(r / w, g / w, b / w) };
  });
  if (!best) return null;
  const [h, s, l] = best.c;
  return `hsl(${h.toFixed(0)} ${(Math.max(.45, s) * 100).toFixed(0)}% ${(Math.min(Math.max(l, .5), .7) * 100).toFixed(0)}%)`;
}
// Four clearly different colors of the cover, as the CSS variables --c1 to --c4, the main one first. Strong colors count more,
// so a small red scarf is one of them.
function shades(img) {
  const all = colorBins(img, 48, ({ s, l, n }) => n ** .55 * (.08 + s * (1 - Math.abs(2 * l - 1))) * (l > .12 && l < .93 ? 1 : .15)).filter(c => c.n > 6), out = [];
  // Other hues first, if they are really there: a red and a green, not three reds.
  const strong = c => c.s > .2 && c.l > .15 && c.l < .88 && c.score > all[0].score * .12, turned = (a, b) => Math.abs((a.h - b.h + 540) % 360 - 180);
  for (const c of all) if (out.length < 3 && strong(c) && out.every(p => turned(p, c) > 32)) out.push(c);
  for (const far of [80, 50, 25]) for (const c of all) {
    if (out.length < 4 && !out.includes(c) && out.every(p => Math.hypot(...p.rgb.map((v, i) => v - c.rgb[i])) > far)) out.push(c);
  }
  while (out.length < 4) out.push(out[out.length - 1] || { h: 0, s: 0, l: .5 });
  return Object.fromEntries(out.map((c, i) => ["--c" + (i + 1),
    `hsl(${c.h.toFixed(0)} ${(Math.min(1, c.s * 1.2) * 100).toFixed(0)}% ${(Math.min(Math.max(c.l, .3), .74) * 100).toFixed(0)}%)`]));
}

const BARS = `<svg viewBox="0 0 100 100" aria-hidden="true">${[22, 46, 66, 38, 72, 50, 26].map((h, i) =>
  `<rect x="${11.5 + i * 11.5}" y="${50 - h / 2}" width="7.5" height="${h}" rx="3.5"/>`).join("")}</svg>`;
let drawn = 0;  // each large drawing needs names of its own for its gradients
// Clear, with the tape on one reel: the shell in one color of the cover, the tape in another. Upright, drawn
// lying down. The reels are elements of their own: a turning part of a large SVG redraws all of it.
function cassette() {
  const id = "d" + ++drawn;
  const pack = (x, n) => `<clipPath id="${id}p${n}"><circle class="wound" cx="${x}" cy="28"/></clipPath><g clip-path="url(#${id}p${n})"><circle cx="${x}" cy="28" r="26.4" style="fill: color-mix(in srgb, var(--c2, #3f3f46) 74%, #000)"/>
    <g fill="none" stroke="#000" stroke-opacity=".17" stroke-width=".4">${Array.from({ length: 11 }, (_, i) => `<circle cx="${x}" cy="28" r="${12.6 + i * 1.25}"/>`).join("")}</g><circle cx="${x}" cy="28" r="26.4" fill="url(#${id}t)"/></g>`;
  const screw = (x, y) => `<circle cx="${x}" cy="${y}" r="1.9" fill="#fff" fill-opacity=".3" stroke="#fff" stroke-opacity=".6" stroke-width=".35"/><path d="M${x - .9} ${y}h1.8M${x} ${y - .9}v1.8" stroke="#000" stroke-opacity=".45" stroke-width=".45"/>`;
  const roller = x => `<circle cx="${x}" cy="56.6" r="3.3" fill="#fff" fill-opacity=".5" stroke="#fff" stroke-opacity=".7" stroke-width=".4"/><circle cx="${x}" cy="56.6" r="1.2" fill="#000" fill-opacity=".4"/>`;
  const dark = "color-mix(in srgb, var(--c1, #52525b) 26%, #101012)";  // not white
  const reel = `<svg class="reel" viewBox="-11.5 -11.5 23 23" aria-hidden="true"><circle r="11.4" style="fill: ${dark}"/><circle r="6.3" style="fill: color-mix(in srgb, var(--c1, #a1a1aa) 60%, #b4b8c0)"/><circle r="11" fill="none" stroke="#fff" stroke-opacity=".3" stroke-width=".45"/><circle r="6.8" fill="none" stroke="#fff" stroke-opacity=".28" stroke-width=".4"/>
    ${[0, 60, 120, 180, 240, 300].map(a => `<path transform="rotate(${a})" d="M-1.15-6.6H1.15L.85-3.7H-.85Z" style="fill: ${dark}"/>`).join("")}<path d="M-2.4-11.2-1.7-8.3H1.7L2.4-11.2" fill="#fff" fill-opacity=".16" stroke="#fff" stroke-opacity=".45" stroke-width=".4"/><path d="M0 8V10.4M-8 0H-10.4M8 0H10.4" stroke="#fff" stroke-opacity=".32" stroke-width=".6"/></svg>`;
  return `<svg viewBox="0 0 64 100" aria-hidden="true"><defs><linearGradient id="${id}g" x2="1" y2=".6"><stop stop-color="#fff" stop-opacity=".5"/><stop offset=".45" stop-color="#fff" stop-opacity=".08"/><stop offset="1" stop-color="#fff" stop-opacity=".2"/></linearGradient>
    <linearGradient id="${id}t" x2="1" y2="1"><stop stop-color="#fff" stop-opacity=".3"/><stop offset=".4" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".35"/></linearGradient></defs><g transform="translate(64 0) rotate(90)">
    <rect width="100" height="64" rx="3.9" style="fill: color-mix(in srgb, var(--c1, #a1a1aa) 62%, #eef1f5)" fill-opacity=".5"/>
    ${pack(28.75, 1)}${pack(71.25, 2)}<path class="tape" fill="none" style="stroke: var(--c2, #3f3f46)" stroke-width=".8"/>
    <rect width="100" height="64" rx="3.9" fill="url(#${id}g)" fill-opacity=".55"/><path d="M0 48.5H100V60.1A3.9 3.9 0 0 1 96.1 64H3.9A3.9 3.9 0 0 1 0 60.1Z" fill="#fff" fill-opacity=".13"/>
    <g fill="none" stroke="#fff"><path d="M.5 48.5H99.5" stroke-opacity=".6" stroke-width=".5"/><path d="M17 63.6 20 49H80L83 63.6" stroke-opacity=".5" stroke-width=".5"/><path d="M8 4.2H92M4 9V44M96 9V44" stroke-opacity=".3" stroke-width=".4"/><rect x="2" y="2" width="96" height="60" rx="2.6" stroke-opacity=".35" stroke-width=".4"/></g>
    ${roller(7.5)}${roller(92.5)}${screw(4.4, 4.6)}${screw(95.6, 4.6)}${screw(50, 53.2)}<rect x="42.5" y="57.4" width="15" height="4.8" rx=".7" fill="#c3c7ce" stroke="#000" stroke-opacity=".3" stroke-width=".4"/><rect x="46.6" y="58.6" width="6.8" height="2.4" rx=".4" fill="#3f3f46"/>
    <g fill="#000" fill-opacity=".3"><circle cx="28.6" cy="58.8" r="1.9"/><circle cx="71.4" cy="58.8" r="1.9"/></g><rect x=".3" y=".3" width="99.4" height="63.4" rx="3.7" fill="none" stroke="#fff" stroke-opacity=".75" stroke-width=".6"/></g></svg>${reel}${reel}`;
}
// Winds the tape: 0 is all of it on the first reel, 1 on the second. It takes the same room on both, so the reels' areas change
// evenly. It leaves each reel on the outside, over the rollers in the corners.
function wind(cassette, done) {
  const wound = cassette.querySelectorAll(".wound"), sizes = [1 - done, done].map(part => Math.sqrt(144 + Math.min(1, Math.max(0, part)) * 553).toFixed(1));
  if (!wound.length || wound[0].getAttribute("r") === sizes[0]) return cassette;
  wound.forEach((e, i) => e.setAttribute("r", sizes[i]));
  // From the roller at the left to where a line touches the reel; the right side is its mirror image.
  const [[lx, ly], [rx, ry]] = sizes.map(r => {
    const x = 28.75 - 4.2, y = 28 - 56.6, far = Math.hypot(x, y), turn = Math.atan2(y, x) - Math.asin(r / far), long = Math.sqrt(far * far - r * r);
    return [4.2 + long * Math.cos(turn), 56.6 + long * Math.sin(turn)];
  });
  cassette.querySelector(".tape").setAttribute("d", `M${lx.toFixed(1)} ${ly.toFixed(1)} 4.2 56.6A3.3 3.3 0 0 0 7.5 59.9H92.5A3.3 3.3 0 0 0 95.8 56.6L${(100 - rx).toFixed(1)} ${ry.toFixed(1)}`);
  return cassette;
}
// Clear like the cassette, so the disc shows, in the cover's colors; one of them reflects in the metal shutter.
// The MD in the corner is cut out of a light block: letters of our own, not the format's trademarked logo.
function minidisc() {
  const id = "d" + ++drawn, body = "M3.5 0H96.5A3.5 3.5 0 0 1 100 3.5V90.5A3.5 3.5 0 0 1 96.5 94H3.5A3.5 3.5 0 0 1 0 90.5V3.5A3.5 3.5 0 0 1 3.5 0Z", ring = "M4.6 47a45.4 45.4 0 1 0 90.8 0a45.4 45.4 0 1 0-90.8 0Z";
  return `<svg viewBox="0 0 100 94" aria-hidden="true"><path d="${body}" style="fill: color-mix(in srgb, var(--c1, #a1a1aa) 62%, #eef1f5)" fill-opacity=".5"/></svg><span class="shine"></span><svg viewBox="0 0 100 94" aria-hidden="true"><defs>
    <linearGradient id="${id}g" x2="1" y2=".55"><stop stop-color="#fff" stop-opacity=".34"/><stop offset=".55" stop-color="#fff" stop-opacity=".05"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
    <linearGradient id="${id}m" x2="0" y2="1">${[[0, 15, "#fff"], [.14, 60, "#e6e8ec"], [.34, 82, "#7c828c"], [.46, 34, "#fff"], [.56, 30, "#fff"], [.74, 78, "#8f959f"], [.9, 72, "#4b4f57"], [1, 55, "#aab0b9"]].map(([at, much, metal]) => `<stop offset="${at}" style="stop-color: color-mix(in srgb, var(--c2, #a1a1aa) ${much}%, ${metal})"/>`).join("")}</linearGradient>
    <pattern id="${id}b" width="1.1" height="4" patternUnits="userSpaceOnUse"><path d="M.3 0V4" stroke="#000" stroke-opacity=".07" stroke-width=".25"/></pattern></defs>
    <path d="${body}${ring}" fill-rule="evenodd" fill="#e4ebf0" fill-opacity=".12"/><path d="${ring}" fill="none" stroke="#fff" stroke-opacity=".55" stroke-width=".5"/><path d="M0 32H40M0 62H40" stroke="#fff" stroke-opacity=".5" stroke-width=".35"/><path d="M0 32H38V62H0Z" fill="#fff" fill-opacity=".1"/>
    <g fill="none" stroke="#fff" stroke-opacity=".45" stroke-width=".4"><path d="M3 10V3H12M97 82V91H86M14 91H3V80"/><circle cx="6.6" cy="87.4" r="1.8"/><circle cx="93.4" cy="87.4" r="1.8"/></g>
    <path fill-rule="evenodd" fill="#fff" fill-opacity=".88" d="M82.9 3H96.1A.9.9 0 0 1 97 3.9V10.1A.9.9 0 0 1 96.1 11H82.9A.9.9 0 0 1 82 10.1V3.9A.9.9 0 0 1 82.9 3ZM83.5 9.6V4.4H85.3L86.4 7.2 87.5 4.4H89.3V9.6H87.8V7L86.9 9.2H85.9L85 7V9.6ZM90.3 9.6V4.4H92.9A2.6 2.6 0 0 1 92.9 9.6ZM91.8 8.3H92.8A1.3 1.3 0 0 0 92.8 5.7H91.8Z"/>
    <path d="M61 32H100V62H61A1.2 1.2 0 0 1 59.8 60.8V33.2A1.2 1.2 0 0 1 61 32Z" fill="url(#${id}m)"/><rect x="59.8" y="32" width="40.2" height="30" fill="url(#${id}b)"/><path d="M96.4 32V62" stroke="#0004" stroke-width=".5"/><path d="M59.8 61.7H100" stroke="#0007" stroke-width=".6"/><path d="M60 32.3H100" stroke="#fff" stroke-width=".5"/>
    <path d="M0 3.5A3.5 3.5 0 0 1 3.5 0H52L18 94H3.5A3.5 3.5 0 0 1 0 90.5Z" fill="url(#${id}g)" opacity=".6"/><path d="${body}" fill="none" stroke="#fff" stroke-opacity=".8" stroke-width=".6"/></svg>`;
}
const SMALL = {
  cassette: `<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="1" y="4.4" width="22" height="15.2" rx="2.4" fill="#3f3f46" stroke="#a1a1aa"/><circle class="hue" cx="8.3" cy="11.6" r="6"/><path d="M6.2 19 7.4 17H16.6L17.8 19" fill="none" stroke="#a1a1aa" stroke-width=".8"/>${
    [8.3, 17].map(x => `<g transform="translate(${x} 11.6)"><g class="reel"><circle r="2.8" fill="#18181b" stroke="#a1a1aa" stroke-width=".6"/><path d="M0-2V2M-2 0H2" stroke="#d4d4d8" stroke-width=".9"/></g></g>`).join("")}</svg>`,
  minidisc: `<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="2.6" width="20" height="18.8" rx="2.2" fill="#27272a" stroke="#85858d"/><g class="glint"><circle class="hue" cx="12" cy="12" r="7.6"/><path d="M12 12 6.2 7.2A7.6 7.6 0 0 1 9.6 4.8ZM12 12 17.8 16.8A7.6 7.6 0 0 1 14.4 19.2Z" fill="#ffffff80"/></g><circle cx="12" cy="12" r="2.3" fill="#0b0b0c"/><rect x="16" y="8" width="6" height="8" rx=".9" style="fill: color-mix(in srgb, var(--album, #a1a1aa) 35%, #f4f4f5)" stroke="#52525b" stroke-width=".6"/></svg>`,
};
// What all pages draw them with. In front of a page's own styles, which add to it.
document.head.insertAdjacentHTML("afterbegin", `<style>
  /* A record as they are: six songs of different lengths with gaps between, a smooth run-out, and grooves too fine to
     count (40 rings looked like 40 songs). Small ones have room for two gaps only. */
  :root { --vinyl: radial-gradient(circle closest-side, #0f0f11 39.5%, transparent 40.5%), repeating-radial-gradient(circle, #ffffff12 0, transparent 1px 1.5px, #ffffff12 2.5px),
            url("data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='-100 -100 200 200'><circle r='100' fill='%230f0f11'/><circle r='97' fill='%2318181a'/><circle r='88.5' fill='%231b1b1e'/><circle r='79.5' fill='%23171719'/><circle r='68.5' fill='%231d1d20'/><circle r='60.5' fill='%23161618'/><circle r='49.5' fill='%231b1b1e'/><circle r='40' fill='%230f0f11'/><g fill='none' stroke='%23040405' stroke-width='1.5'><circle r='49.5'/><circle r='60.5'/><circle r='68.5'/><circle r='79.5'/><circle r='88.5'/></g><g fill='none' stroke='%233a3a41' stroke-width='.5'><circle r='48.5'/><circle r='59.5'/><circle r='67.5'/><circle r='78.5'/><circle r='87.5'/></g></svg>") center / 100%;
          --shiny-vinyl: conic-gradient(transparent 0 40deg, #ffffff2b 60deg, transparent 80deg 215deg, #ffffff1c 240deg, transparent 262deg), var(--vinyl);  /* light catches the grooves */
          --small-vinyl: radial-gradient(circle closest-side, transparent 52%, #45454c 56% 58%, transparent 62% 74%, #45454c 78% 80%, transparent 84%), #17171a; }
  .disc { position: relative; display: block; flex: none; border-radius: 50%; }
  .disc .turn { position: absolute; top: 0; right: 0; bottom: 0; left: 0; border-radius: 50%; overflow: hidden; }
  .disc.record .turn::after { content: ""; position: absolute; top: 32%; right: 32%; bottom: 32%; left: 32%; border-radius: 50%;
      background: radial-gradient(circle closest-side, #0b0b0c 0 9%, transparent 12%), linear-gradient(100deg, #0000 48%, #ffffff40 48% 56%, #0000 56%), var(--album, #a1a1aa); }
  .disc.cd .turn { background: conic-gradient(#e8eaee, #ffd3e4 25deg, #cfe0ff 55deg, #cdf7e6 80deg, #fff3c4 100deg, #dfe2e8 130deg, #b9bec8 180deg,
                               #e8eaee 205deg, #d9ccff 235deg, #c4ecff 260deg, #d5f8d0 280deg, #e3e6eb 310deg, #b9bec8 340deg, #e8eaee); }
  .disc.cd .turn::after { content: ""; position: absolute; top: 0; right: 0; bottom: 0; left: 0; border-radius: 50%;
      background: radial-gradient(circle, #0b0b0c 0 10.5%, #ffffffb0 11.5% 13%, var(--album, #a1a1aa) 14% 22%, #ffffff66 23% 25%, transparent 26% 97%, #6b7280 99%); }
  /* Bars in another color of the cover, or the edge's: white ones clashed with some covers. */
  .disc.stream { --c: var(--album, #60a5fa); } .disc.stream .turn { box-shadow: inset 0 0 0 2px var(--c);
      background: radial-gradient(circle at 35% 30%, color-mix(in srgb, var(--c) 42%, #000), color-mix(in srgb, var(--c) 26%, #000) 60%, color-mix(in srgb, var(--c) 14%, #000)); }
  .disc.stream svg { position: absolute; top: 0; right: 0; bottom: 0; left: 0; width: 100%; height: 100%; }
  .disc.stream rect { fill: var(--bars, var(--c)); transform-origin: 50px 50px; }
</style>`);
document.head.insertAdjacentHTML("beforeend", `<style>
  .disc.cassette, .disc.minidisc { border-radius: 0; } .disc.cassette > svg, .disc.minidisc > svg { position: absolute; display: block; top: 0; right: 0; bottom: 0; left: 0; width: 100%; height: 100%; }
  .disc.cassette:not(.small) { border-radius: 6.1% / 3.9%; } .disc.cassette:not(.small) > .reel { top: 17.25%; left: 38.28%; width: 35.94%; height: 23%; } .disc.cassette:not(.small) > .reel + .reel { top: 59.75%; animation-duration: 3.4s; }
  .disc .reel { animation: unspin 4.5s linear infinite var(--play, running); }
  .disc.minidisc:not(.small) { border-radius: 3.5% / 3.72%; } .disc .shine { position: absolute; left: 5%; top: 2.13%; width: 90%; height: 95.74%; border-radius: 50%; animation: spin 3s linear infinite var(--play, running);
    background: radial-gradient(circle closest-side, #17181b 0 6%, #d9dce1 7% 9%, #8d929b 10% 22%, #e4e6ea 23% 24%, #0000 25%), repeating-radial-gradient(circle closest-side, #0000 0 1.6%, #00000014 1.8% 2.2%), radial-gradient(circle closest-side, #dfe2e8d0 25% 37%, #0000 39%),
      conic-gradient(from 10deg, #ffffff90, #fff0 20deg 78deg, #ffffff48 94deg, #fff0 110deg 166deg, #ffffff90 186deg, #fff0 206deg 258deg, #ffffff48 274deg, #fff0 290deg 344deg, #ffffff90),
      conic-gradient(from 10deg, var(--c1, #a1a1aa), var(--c2, #d4d4d8) 50deg, var(--c3, #71717a) 95deg, var(--c4, #e4e4e7) 140deg, var(--c1, #a1a1aa) 185deg, var(--c3, #71717a) 230deg, var(--c2, #d4d4d8) 275deg, var(--c4, #e4e4e7) 318deg, var(--c1, #a1a1aa)); }
  .disc .shine::after { content: ""; position: absolute; top: 38.8%; right: 38.8%; bottom: 38.8%; left: 38.8%; border-radius: 50%;  /* notches in the metal middle, which show that it turns */
    background: radial-gradient(circle closest-side, #17181b 0 27%, #d9dce1 31% 44%, #0000 47%), conic-gradient(#17181b8c 0 16deg, #0000 17deg 119deg, #17181b8c 120deg 136deg, #0000 137deg 239deg, #17181b8c 240deg 256deg, #0000 257deg); }
  .disc .hue { fill: var(--album, #a1a1aa); } .disc .glint { transform-box: fill-box; transform-origin: center; animation: spin 3s linear infinite var(--play, running); }
  @keyframes spin { to { transform: rotate(360deg); } } @keyframes unspin { to { transform: rotate(-360deg); } }
  @keyframes bar { from { transform: scaleY(.35); } to { transform: scaleY(1); } }
</style>`);
function disc(kind, small) {
  const e = document.createElement("span");
  e.className = `disc ${kind}${small ? " small" : ""}`;
  e.innerHTML = small && SMALL[kind] || (kind === "cassette" ? cassette() : kind === "minidisc" ? minidisc() : `<span class="turn">${kind === "stream" ? BARS : ""}</span>`);
  return wind(e, 0);
}

// The cover's main colors, much as on /watch: colorful bins count more than grey, black and white ones.
const GREY = "#a1a1aa", colors = new Map();
// [main color, second one, the bars' color, those of a cassette and a MiniDisc]
function tints(img) {
  const all = colorBins(img, 32, ({ s, l, n }) => n * (0.15 + s) * (l > .1 && l < .9 ? 1 : .1));
  const second = all.find(c => Math.hypot(...all[0].rgb.map((v, i) => v - c.rgb[i])) > 70) || all[0];
  // Light enough to see as a line on black.
  const [main, other] = [all[0], second].map(c => `hsl(${c.h.toFixed(0)} ${(Math.min(1, c.s) * 100).toFixed(0)}% ${
    (Math.min(Math.max(c.l, .52), .72) * 100).toFixed(0)}%)`);
  return [main, other, accent(img, all[0]) || main, shades(img)];
}
// Gives an element these colors, for the disc in it.
const paint = (e, c) => { for (const [name, color] of Object.entries({ "--album": c[0], "--bars": c[2], ...c[3] })) e.style.setProperty(name, color); };

const OURS = /\b(release-group|release)\/[0-9a-f]{8}-/i, THEIRS = /discogs\.com\//i;  // a link to a record on MusicBrainz, and on Discogs
const searchOf = text => THEIRS.test(text) ? "https://" + text.match(/([\w-]+\.)*discogs\.com\/\S*/i)[0] : "https://www.discogs.com/search/?" + new URLSearchParams({ q: text, type: "release" });
// What Discogs' terms ask for next to its data: these words, and a link to where it is there.
const provided = (...urls) => ["Data provided by ", ...urls.flatMap((url, i) => [i ? ", " : "", el("a", { href: url, target: "_blank", rel: "noopener" }, i ? String(i + 1) : "Discogs")]), "."];

// The sleeve of an album without a cover: shapes as on our record labels, and a line that is ours, not the album's. Each album keeps
// its own. An address like those of the covers, so it stands in for one everywhere, its colors too.
const sleeve = (() => {
  const teal = "#1d7770", blue = "#1c4fa3", cream = "#f3ead7", wine = "#7d1b34", pink = "#ef9fb4", ink = "#101013";
  const PAPERS = [[teal, cream, pink, ink, cream], [blue, cream, pink, ink, cream], [cream, blue, pink, ink, ink], [wine, pink, cream, ink, cream], [pink, blue, cream, ink, ink]];  // paper, three colors, letters
  const SHAPES = [
    (a, b, c) => `<path d="M0 0H36A36 36 0 0 1 0 36Z" fill="${c}"/><circle cx="68" cy="30" r="21" fill="${a}"/><path d="M34 38H50V51H34Z" fill="${b}"/>`,
    (a, b, c) => `<path d="M50 0A28 28 0 0 1 50 56Z" fill="${a}"/><path d="M50 0A28 28 0 0 0 50 56Z" fill="${b}"/><path d="M0 0H12V56H0Z" fill="${c}"/>`,
    (a, b, c) => `<circle cx="27" cy="30" r="21" fill="${a}"/><circle cx="50" cy="30" r="21" fill="${b}"/><circle cx="73" cy="30" r="21" fill="${c}"/>`,
    (a, b) => `<path d="M100 0V58A58 58 0 0 1 42 0Z" fill="${a}"/><circle cx="25" cy="34" r="14" fill="${b}"/>`];
  const LINES = [["Judge it by", "the sound."], ["Lost its jacket."], ["Cover\u2019s blown."]];
  return key => {
    let sum = 0x811c9dc5;  // from the key alone, so the same on every screen
    for (const c of String(key)) sum = Math.imul(sum ^ c.codePointAt(0), 0x01000193) >>> 0;
    const of = list => { const one = list[(sum >>> 8) % list.length]; sum = Math.imul(sum ^ 7, 0x01000193) >>> 0; return one; };
    const [paper, a, b, c, letters] = of(PAPERS), shapes = of(SHAPES), lines = of(LINES);
    return "data:image/svg+xml," + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="1000" height="1000"><path d="M0 0H100V100H0Z" fill="${paper}"/>${shapes(a, b, c)}<g fill="${letters}" font-family="Helvetica Neue,Helvetica,Arial,Roboto,sans-serif" font-weight="700" font-size="11.5" letter-spacing="-.35">${lines.map((line, i) => `<text x="7" y="${92 - 11.5 * (lines.length - 1 - i)}">${line}</text>`).join("")}</g></svg>`);
  };
})();

// An image that also tells its colors; the plain way, without colors, when its host does not allow reading them.
function cover(urls, size, then) {
  const img = el("img", { className: "art", width: size, height: size, alt: "", loading: "lazy" });
  const left = urls.filter(Boolean);
  const next = () => {
    const url = left.shift();
    if (!url) { img.removeAttribute("src"); img.onerror = null; return; }
    if (then) img.crossOrigin = "anonymous";
    img.onload = () => {
      if (!then) return;
      try { const c = colors.get(url) || tints(img); colors.set(url, c); then(c); } catch (e) { /* not readable */ }
    };
    img.onerror = () => {
      if (!img.crossOrigin) return next();
      img.removeAttribute("crossorigin");
      img.src = url;
    };
    img.src = url;
  };
  next();
  return img;
}
