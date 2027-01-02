"""Makes the website: docs/index.html, its pictures, and a page of every guide in docs/. .github/workflows/website.yml runs it.

    python3 scripts/website.py site

Only knows the Markdown that the guides use. Pages that are not in PAGES stay on GitHub.
"""
import html
import re
import shutil
import sys
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "docs"
PROJECT = "https://github.com/groovesignal/groovesignal"
BLUE, RED, YELLOW, TEAL, PINK, VIOLET = ("#1c4fa3", "#f0ead8"), ("#c8283c", "#f0ead8"), ("#f2c230", "#141414"), ("#2f9fa8", "#141414"), ("#ef9fb4", "#141414"), ("#6d3fa0", "#f0ead8")
PAGES = {"guides": YELLOW, "getting-started": BLUE, "guide-mac": TEAL, "guide-windows": BLUE, "guide-raspberry-pi": RED, "guide-synology": YELLOW,
         "guide-unraid": PINK, "guide-linux": TEAL, "using": PINK, "phone": BLUE, "problems": RED, "updates": YELLOW, "server": BLUE, "https": PINK, "privacy": TEAL, "matching": VIOLET}


def address(link):
    """Where a link of a guide goes on the website."""
    page = re.fullmatch(r"([a-z-]+)\.md(#.*)?", link)
    if not page:
        return link
    return f"{page[1]}.html{page[2] or ''}" if page[1] in PAGES else f"{PROJECT}/blob/main/docs/{link}"


def anchor(title):
    """The same name that GitHub gives a heading, so links work in both places."""
    return re.sub(r"[^\w\- ]", "", re.sub(r"[`*]", "", title).lower()).replace(" ", "-")


def inline(text):
    """Code, pictures, links, bold and italics in one line."""
    kept = []

    def keep(piece):
        kept.append(piece)
        return f"\0{len(kept) - 1}\0"
    text = re.sub(r"`([^`]+)`", lambda m: keep(f"<code>{html.escape(m[1])}</code>"), text)
    text = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", lambda m: keep(f'<img src="{m[2]}" alt="{html.escape(m[1])}" loading="lazy">'), text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", lambda m: keep(f'<a href="{address(m[2])}">') + m[1] + keep("</a>"), text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", re.sub(r"&(?!\w+;)", "&amp;", text))
    text = re.sub(r"\*([^*\s][^*]*?)\*", r"<em>\1</em>", text)
    while "\0" in text:
        text = re.sub(r"\0(\d+)\0", lambda m: kept[int(m[1])], text)
    return text


def blocks(lines):
    """The HTML of some lines of Markdown."""
    out, i = [], 0

    def until(start, stop):
        end = start
        while end < len(lines) and not stop(lines[end]):
            end += 1
        return end
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
        elif line.startswith("```"):
            end = until(i + 1, lambda x: x.startswith("```"))
            code = html.escape("\n".join(lines[i + 1:end]))
            out.append(f'<div class="code"><pre><code>{code}</code></pre></div>')
            i = end + 1
        elif heading := re.match(r"(#+) (.*)", line):
            level = len(heading[1])
            out.append(f'<h{level} id="{anchor(heading[2])}">{inline(heading[2])}</h{level}>')
            i += 1
        elif line.startswith("|"):
            end = until(i, lambda x: not x.startswith("|"))
            rows = [[inline(cell.strip()) for cell in row.strip().strip("|").split("|")] for row in lines[i:end]]
            head, body = "".join(f"<th>{c}</th>" for c in rows[0]), "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows[2:])
            out.append(f'<div class="table"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')
            i = end
        elif line.startswith(">"):
            end = until(i, lambda x: not x.startswith(">"))
            out.append(f"<blockquote>{blocks([x[1:].removeprefix(' ') for x in lines[i:end]])}</blockquote>")
            i = end
        elif first := re.match(r"(\d+\.|-) +", line):
            tag, mark, items, loose = ("ul", r"- +", [], False) if first[1] == "-" else ("ol", r"\d+\. +", [], False)
            while i < len(lines) and (start := re.match(mark, lines[i])):
                width = len(start[0])
                end = until(i + 1, lambda x: x.strip() and not x.startswith(" " * width))
                item = [lines[i][width:]] + [x[width:] for x in lines[i + 1:end]]
                loose = loose or not item[-1].strip() and end < len(lines) and re.match(mark, lines[end])
                items.append(blocks(item))
                i = end
            if not loose:
                items = [re.sub(r"^<p>(.*?)</p>", r"\1", item, count=1, flags=re.S) for item in items]
            out.append(f"<{tag}>" + "".join(f"<li>{item}</li>" for item in items) + f"</{tag}>")
        elif line.startswith("<"):
            end = until(i, lambda x: not x.strip())
            out.append("\n".join(lines[i:end]))
            i = end
        else:
            end = until(i + 1, lambda x: not x.strip() or re.match(r"- |\d+\. |```|#|\||>", x))
            out.append(f"<p>{inline(' '.join(lines[i:end]))}</p>")
            i = end
    return "\n".join(out)


def page(name):
    text = (DOCS / f"{name}.md").read_text()
    title, rest = re.match(r"# ([^\n]*)\n(.*)", text, re.S).groups()
    contents = "".join(f'<li><a href="#{anchor(t)}">{inline(t)}</a></li>' for t in re.findall(r"^## (.*)", rest, re.M))
    color, ink = PAGES[name]
    return (FRAME.replace("{{name}}", name).replace("{{title}}", html.escape(title)).replace("{{heading}}", inline(title)).replace("{{color}}", color).replace("{{ink}}", ink)
            .replace("{{contents}}", f"<nav class=\"steps\" aria-label=\"On this page\"><ul>{contents}</ul></nav>" if contents else "")
            .replace("{{project}}", PROJECT).replace("{{body}}", blocks(rest.split("\n"))))


FRAME = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{{title}} - GrooveSignal</title>
<link rel="canonical" href="https://groovesignal.app/{{name}}.html">
<link rel="icon" href="images/icon.svg" type="image/svg+xml">
<style>
:root{color-scheme:light dark;--color:{{color}};--on:{{ink}};--paper:#fffdf7;--ink:#141414;--line:#1414142e;--code:#f0ead8;--box:#141414;--foot:#141414;--dim:100%;--pad:clamp(20px,5vw,80px)}
@media(prefers-color-scheme:dark){:root{--paper:#171615;--ink:#ece6d6;--line:#ece6d633;--code:#33302a;--box:#0b0b0b;--foot:#0b0b0b;--dim:90%}}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:28px}
body{margin:0;background:var(--paper);color:var(--ink);font:400 18px/1.6 "Helvetica Neue",Helvetica,Arial,sans-serif;-webkit-font-smoothing:antialiased;overflow-wrap:break-word}
h1,h2,h3{font-weight:700;letter-spacing:-.035em;line-height:1.05;text-wrap:balance}h1{font-size:clamp(44px,6.4vw,104px);letter-spacing:-.045em;line-height:.95;margin:clamp(28px,5vw,72px) 0 0;max-width:11em}
a{color:inherit;text-underline-offset:3px}:focus-visible{outline:3px solid currentColor;outline-offset:3px;border-radius:4px}
header{background:color-mix(in srgb,var(--color) var(--dim),#000);color:var(--on);padding:0 var(--pad) clamp(32px,4.5vw,68px)}header nav{display:flex;flex-wrap:wrap;gap:8px 28px;align-items:center;padding:24px 0;font-weight:700}header nav a{text-decoration:none}header nav a:hover{text-decoration:underline}
.brand{display:flex;align-items:center;gap:12px;margin-right:auto;font-weight:700;font-size:22px;letter-spacing:-.03em}.brand img{width:38px;border-radius:7px;box-shadow:0 0 0 2px color-mix(in srgb,currentColor 30%,transparent)}
.wrap{display:grid;grid-template-columns:minmax(0,740px) 250px;justify-content:space-between;gap:clamp(32px,5vw,90px);padding:clamp(28px,4vw,60px) var(--pad) 90px;max-width:1280px}
.steps{position:sticky;top:32px;align-self:start;order:2;font-size:16px;line-height:1.35}.steps ul{list-style:none;margin:0;padding:0;border-top:3px solid}.steps li{margin:0;border-bottom:1px solid var(--line)}.steps a{display:block;padding:10px 0;text-decoration:none;font-weight:700}.steps a:hover{text-decoration:underline}
main>:first-child{margin-top:0}main h2{font-size:clamp(30px,3vw,42px);margin:64px 0 18px}main h3{font-size:24px;letter-spacing:-.025em;margin:38px 0 10px}p,ul,ol{margin:0 0 18px}main ul,main ol{padding-left:1.5em}main li{margin:8px 0;padding-left:.25em}main li::marker{font-weight:700}main li>p{margin:0 0 10px}main li>ul{margin:6px 0}
main img{display:block;max-width:100%;height:auto;border-radius:8px;box-shadow:0 0 0 1px #8883;margin:14px 0 22px}main img[align=right]{float:right;margin:0 0 16px 28px;max-width:48%}main h2{clear:both}
code{font:.86em/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;background:var(--code);border-radius:5px;padding:.15em .4em}p>code{display:inline-block;max-width:100%;overflow-wrap:anywhere}
.code{position:relative;margin:14px 0 20px}pre{margin:0;background:var(--box);box-shadow:0 0 0 1px #8883;color:#f0ead8;border-radius:10px;padding:20px 100px 20px 22px;white-space:pre-wrap}pre code{background:none;padding:0;font-size:15px}
.code button{position:absolute;top:12px;right:12px;border:0;border-radius:99px;padding:8px 16px;font:700 14px/1.2 inherit;font-family:inherit;background:#f0ead8;color:#141414;cursor:pointer}.code button:hover{background:#fff}
.table{overflow-x:auto;margin:16px 0 24px}table{border-collapse:collapse;width:100%;font-size:16px;line-height:1.45}th{text-align:left;border-bottom:3px solid}td{border-bottom:1px solid var(--line);vertical-align:top}th,td{padding:11px 18px 11px 0;overflow-wrap:break-word}td code{overflow-wrap:anywhere}
.table:has(img) table{table-layout:fixed}.table:has(img) :is(th,td){padding-right:8px}.table:has(img) :is(th,td)+*{padding:11px 0 11px 8px}.table img{margin:4px 0}
blockquote{margin:22px 0;padding:16px 20px;background:color-mix(in srgb,#f2c230 var(--dim),#000);color:#141414;border-radius:8px}blockquote p{margin:0}
footer{background:var(--foot);color:#f0ead8;padding:40px var(--pad);display:flex;flex-wrap:wrap;gap:16px 34px;align-items:center;font-weight:700}footer a:not(.brand){text-underline-offset:5px}footer .brand{text-decoration:none}@media(max-width:1500px){footer .brand{flex-basis:100%}}
@media(max-width:980px){.wrap{grid-template-columns:minmax(0,1fr)}.steps{position:static;order:0}.steps a{padding:12px 0}}
@media(max-width:560px){body{font-size:17px}main img[align=right]{float:none;max-width:100%;margin:0 0 20px}pre{padding:62px 18px 18px}header nav a:nth-child(n+3){display:none}}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
</style></head><body>
<header><nav><a class="brand" href="./"><img src="images/icon.svg" alt="">GrooveSignal</a><a href="guides.html">Guides</a><a href="getting-started.html">Set it up</a><a href="problems.html">Problems</a><a href="using.html">Using it</a><a href="{{project}}">GitHub</a></nav><h1>{{heading}}</h1></header>
<div class="wrap">{{contents}}<main>
{{body}}
</main></div>
<footer><a class="brand" href="./"><img src="images/icon.svg" alt="">GrooveSignal&trade;</a><a href="getting-started.html">Set it up</a><a href="guides.html">Guides</a><a href="using.html">Using it</a><a href="phone.html">On your phone</a><a href="problems.html">Problems</a><a href="updates.html">Updates</a><a href="https.html">HTTPS</a><a href="privacy.html">Privacy</a><a href="{{project}}">GitHub</a></footer>
<script>
if (navigator.clipboard) document.querySelectorAll(".code").forEach(box => {
  const button = document.createElement("button"); button.type = "button"; button.textContent = "Copy";
  button.onclick = async () => { await navigator.clipboard.writeText(box.querySelector("code").textContent); button.textContent = "Copied"; setTimeout(() => button.textContent = "Copy", 2000); };
  box.append(button);
});
</script></body></html>
"""


def main(target):
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(DOCS / "images", target / "images", dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.html"))
    shutil.copy(DOCS.parent / "backend/static/labels.js", target)  # the app's own record labels, for the records on the first page
    first = re.sub(re.escape(PROJECT) + r"/blob/main/docs/([a-z-]+\.md)", lambda m: address(m[1]), (DOCS / "index.html").read_text())
    (target / "index.html").write_text(first)
    for name in PAGES:
        (target / f"{name}.html").write_text(page(name))


if __name__ == "__main__":
    main(*sys.argv[1:] or ["site"])
