#!/usr/bin/env python3
"""The website, the guides and the project's front page, to look at on this computer before they are online:

    python3 scripts/preview_website.py             then open http://localhost:8000
    python3 scripts/preview_website.py --phone     also for a phone or tablet on the same network

Open pages load again when a file changes. Links to GitHub lead to /github/, which looks much like it there."""
import functools
import http.server
import importlib
import re
import shutil
import sys
import tempfile
import threading
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import website  # noqa: E402

PORT = 8000
RELOAD = """<script>{let seen; setInterval(async () => { try { const now = await (await fetch("/changed")).text(); if (seen && now !== seen) location.reload(); seen = now; } catch {} }, 1000)}</script>"""
GITHUB = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>
:root{{color-scheme:light dark;--ink:#1f2328;--paper:#fff;--line:#d1d9e0;--soft:#f6f8fa;--link:#0969da}}@media(prefers-color-scheme:dark){{:root{{--ink:#f0f6fc;--paper:#0d1117;--line:#3d444d;--soft:#151b23;--link:#4493f8}}}}
body{{margin:0;padding:24px 16px;background:var(--paper);color:var(--ink);font:16px/1.5 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif;overflow-wrap:break-word}}main,p.top{{max-width:916px;box-sizing:border-box;margin:auto}}p.top{{padding:0 0 16px;font-size:14px}}main{{border:1px solid var(--line);border-radius:6px;padding:32px}}@media(max-width:600px){{main{{padding:16px}}}}
h1,h2,h3{{line-height:1.25;margin:24px 0 16px}}h1{{font-size:2em;margin-top:0}}h1,h2{{border-bottom:1px solid var(--line);padding-bottom:.3em}}h3{{font-size:1.25em}}p,ul,ol,pre,table,blockquote{{margin:0 0 16px}}ul,ol{{padding-left:2em}}li+li{{margin-top:4px}}a{{color:var(--link)}}img{{max-width:100%;height:auto}}
code{{font:85%/1.45 ui-monospace,Menlo,Consolas,monospace;background:var(--soft);border-radius:6px;padding:.2em .4em}}pre{{background:var(--soft);border-radius:6px;padding:16px;overflow:auto}}pre code{{padding:0;background:none}}.table{{overflow:auto}}table{{border-collapse:collapse}}th,td{{border:1px solid var(--line);padding:6px 13px;text-align:left}}blockquote{{border-left:4px solid var(--line);padding:0 16px}}
</style></head><body><p class="top"><a href="/">Back to the website</a></p><main>{body}</main></body></html>"""


def changed():
    """A number that is another one after any change to what the pages are made of."""
    return max(p.stat().st_mtime_ns for p in [ROOT / "README.md", ROOT / "scripts/website.py", ROOT / "backend/static/labels.js", ROOT / "docs", *(ROOT / "docs").rglob("*")])


def build(folder):
    importlib.reload(website)
    forms = re.compile(re.escape(website.PROJECT) + r"/(?:(?:issues|discussions)/new[\w/?=-]*|tree/main/firmware)")  # only on GitHub itself
    website.main(folder)
    shutil.copytree(ROOT / "docs/setup", folder / "setup", dirs_exist_ok=True)
    for path in folder.glob("*.html"):
        text = re.sub(re.escape(f'"{website.PROJECT}') + r'(?:/blob/main/(docs/[a-z-]+)\.md)?([#"])', lambda m: f'"/github/{m[1] + ".html" if m[1] else ""}{m[2]}', path.read_text())
        path.write_text(forms.sub("/github/", text).replace('"https://groovesignal.com/', '"/').replace("</body>", RELOAD + "</body>"))
    github = folder / "github"
    shutil.copytree(ROOT / "docs/images", github / "docs/images", dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.html"))
    for name, shown in (("LICENSE", "LICENSE.txt"), ("scripts/songrec/LICENSE", "scripts/songrec/LICENSE.txt"), ("deploy/groovesignal.service", "deploy/groovesignal.service")):
        (github / shown).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, github / shown)
    website.address = lambda link: forms.sub("/github/", re.sub(r"\.md(?=#|$)", ".html", re.sub(r"LICENSE$", "LICENSE.txt", link)).replace("https://groovesignal.com/", "/"))
    for path in [ROOT / "README.md", *(ROOT / "docs").glob("*.md")]:
        page = github / ("index.html" if path.name == "README.md" else f"docs/{path.stem}.html")
        page.write_text(GITHUB.format(title=path.name, body=website.blocks(path.read_text().split("\n"))).replace("</body>", RELOAD + "</body>"))


class Preview(http.server.SimpleHTTPRequestHandler):
    lock, made = threading.Lock(), None

    def do_GET(self):
        with self.lock:
            if (now := changed()) != Preview.made:
                Preview.made = now
                try:
                    build(Path(self.directory))
                except Exception:  # half written: the pages stay as they were until the next change
                    traceback.print_exc()
        if self.path != "/changed":
            return super().do_GET()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(str(now).encode())

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args):
        pass


def main():
    if sys.argv[1:] not in ([], ["--phone"]):
        raise SystemExit(__doc__)
    with tempfile.TemporaryDirectory() as folder:
        server = http.server.ThreadingHTTPServer(("0.0.0.0" if sys.argv[1:] else "127.0.0.1", PORT), functools.partial(Preview, directory=folder))
        print(f"Open http://localhost:{PORT}" + (f", or port {PORT} at this computer's address on a phone" if sys.argv[1:] else "") + ". Ctrl+C stops it.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
