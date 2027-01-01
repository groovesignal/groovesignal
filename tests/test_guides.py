"""The setup guides, docs/guide-*.md: what they have in common stays the same in all of them. And the website made from them."""
import importlib
import re
import tempfile
import unittest
from pathlib import Path

from scripts import preview_website, website

DOCS = Path(__file__).resolve().parent.parent / "docs"


def shared(name):
    """The guide from the microphone up to the end, without the numbers of its steps and its own address."""
    text = (DOCS / name).read_text()
    text = text[text.index(". Set up the microphone"):text.index("## Good to know")]
    return re.sub(r"1\. Connect the microphone .*", "", re.sub(r"## \d\.", "##", text))


class Guides(unittest.TestCase):
    def test_the_microphones_steps_are_the_same_everywhere(self):
        guides = sorted(path.name for path in DOCS.glob("guide-*.md"))
        self.assertEqual(len(guides), 6)
        for name in guides:
            self.assertEqual(shared(name), shared("guide-mac.md"), name)

    def test_every_guide_is_on_the_first_page(self):
        first = (DOCS / "getting-started.md").read_text()
        for path in DOCS.glob("guide-*.md"):
            self.assertIn(f"({path.name})", first)

    def test_the_pictures_are_there(self):
        for path in [*DOCS.glob("guide-*.md"), DOCS / "phone.md"]:
            for picture in re.findall(r'src="([^"]+)"', path.read_text()):
                self.assertTrue((DOCS / picture).is_file(), picture)

    def test_the_https_guide_starts_the_add_on_as_it_is_built(self):
        guide, folder = (DOCS / "https.md").read_text(), DOCS.parent / "https"
        built = "".join((folder / name).read_text() for name in ("Dockerfile", "traefik.yml", "route.yml"))
        for name in ("DUCKDNS_NAME", "DUCKDNS_TOKEN", "RECEIVER", "/data", "host.docker.internal", "8443"):
            self.assertIn(name, guide)
            self.assertIn(name, built)
        self.assertEqual(guide.count("host.docker.internal:host-gateway"), 3)  # each way to start it finds the receiver
        self.assertEqual(guide.count("groovesignal-https:/data") + guide.count(" name: groovesignal-https\n"), 3)  # and keeps the certificate
        for picture in re.findall(r'src="([^"]+)"', guide):
            self.assertTrue((DOCS / picture).is_file(), picture)

    def test_the_website_has_every_guide_and_picture(self):
        page = (DOCS / "index.html").read_text()
        for path in DOCS.glob("guide-*.md"):
            self.assertIn(f"/docs/{path.name}\"", page)
        body, script = page.split("<script>")
        pictures = re.findall(r'(?:src="|href="|url\()(images/[^")]+)', body)
        covers = re.findall(r'"([a-z]+(?:-[a-z]+)+)"', script.replace('"aria-pressed"', ""))
        self.assertGreater(len(covers), 10)
        for picture in pictures + [f"images/covers/{name}.svg" for name in covers]:
            self.assertTrue((DOCS / picture).is_file(), picture)

    def test_every_link_on_the_website_leads_somewhere(self):
        with tempfile.TemporaryDirectory() as folder:
            website.main(folder)
            pages = {path.name: path.read_text() for path in Path(folder).glob("*.html")}
            self.assertEqual(len(pages), len(website.PAGES) + 1)
            for name, page in pages.items():
                body = re.sub(r"<(style|script|pre)\b.*?</\1>", "", page, flags=re.S)
                self.assertNotRegex(re.sub(r"<code>.*?</code>|<[^>]+>", "", body, flags=re.S), r"\*\*|\]\(|`|\0", name)  # Markdown that was not understood
                for link in re.findall(r'(?:href|src)="([^"]+)"', body):
                    if link.startswith("https://"):
                        self.assertFalse(re.search(r"/docs/(guide-|getting|using)", link), link)
                        continue
                    file, _, place = link.partition("#")
                    self.assertTrue((Path(folder) / file).exists(), f"{name}: {link}")
                    if place and place != "top":
                        self.assertIn(f'id="{place}"', pages[file or name], f"{name}: {link}")

    def test_the_apps_links_to_the_website_lead_somewhere(self):
        links = {link for path in (DOCS.parent / "backend/static").glob("*.*") if path.suffix in (".html", ".js")
                 for link in re.findall(r"https://groovesignal\.app/([a-z-]+)\.html(?:#([\w-]+))?", path.read_text())}
        self.assertIn(("phone", ""), links)
        for name, place in links:
            self.assertIn(name, website.PAGES)
            if place:
                self.assertIn(f'id="{place}"', website.page(name), name)

    def test_the_preview_stays_on_this_computer(self):
        with tempfile.TemporaryDirectory() as folder:
            try:
                preview_website.build(Path(folder))
            finally:
                importlib.reload(website)
            pages = [path for path in Path(folder).rglob("*.html") if path.parent.name != "setup"]
            self.assertEqual(len(pages), len(website.PAGES) + 2 + len(list(DOCS.glob("*.md"))))
            for path in pages:
                for link in re.findall(r'(?:href|src|srcset)="([^"#]+)', re.sub(r"<(style|script|pre)\b.*?</\1>", "", path.read_text(), flags=re.S)):
                    self.assertNotRegex(link, r"://([^/]*\.)?(groovesignal\.|github\.com/groovesignal|ghcr\.io/groovesignal)", path)
                    if "://" not in link:
                        self.assertTrue((Path(folder) / link[1:] if link[0] == "/" else path.parent / link).exists(), f"{path.name}: {link}")

    def test_every_page_can_be_reached(self):
        with tempfile.TemporaryDirectory() as folder:
            website.main(folder)
            links = {path.stem: set(re.findall(r'href="([a-z-]+)\.html', path.read_text())) for path in Path(folder).glob("*.html")}
            for path in Path(folder).glob("*.html"):
                self.assertIn('href="guides.html"', re.search(r"<nav.*?</nav>", path.read_text(), re.S)[0], path.name)  # at the top of every page
        found, more = set(), {"index"}
        while more:
            found |= more
            more = set().union(*(links[name] for name in more)) - found
        self.assertEqual(set(website.PAGES) - found, set())
        self.assertEqual(set(website.PAGES) - links["guides"] - {"guides"}, set())  # the list of guides has them all

    def test_a_guide_becomes_a_page(self):
        made = website.blocks("1. Press **Go** *now* & `a<b*c*`\n\n   ```sh\n   x && y\n   ```\n2. See [more](updates.md#update), [all](api.md)\n\n| A | B |\n|---|---|\n| 1 | 2 |".split("\n"))
        self.assertIn("<li>Press <strong>Go</strong> <em>now</em> &amp; <code>a&lt;b*c*</code>", made)
        self.assertIn("<pre><code>x &amp;&amp; y</code></pre>", made)
        self.assertIn('<a href="updates.html#update">more</a>', made)
        self.assertIn(f'<a href="{website.PROJECT}/blob/main/docs/api.md">all</a>', made)
        self.assertIn("<td>1</td><td>2</td>", made)
        self.assertEqual(website.anchor("2. Let `it` in, now?"), "2-let-it-in-now")


if __name__ == "__main__":
    unittest.main()
