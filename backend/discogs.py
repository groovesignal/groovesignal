"""Finds the pressing someone has on Discogs, which knows many records MusicBrainz lacks, and takes its sides from there. It asks
when someone looks for a pressing, when MusicBrainz doesn't tell the sides of a record they saved (Api.ask_sides), and again when one of
these is shown (Api.renew), with their own token (kept as the scrobblers keep theirs)."""
import contextlib
import re
import urllib.error
import urllib.parse

from .scrobble import Account, Refused

MOST = 25  # pressings listed
OPENED, KEPT = 5, 3  # of them, when nobody picks one: looked into, the ones most people have, and ways to divide the songs taken from those
NUMBERED = re.compile(r" \(\d+\)(?=$| - |,| &)")  # "Genesis (2)" is the second one called that there
LINK = re.compile(r"discogs\.com/(?:[\w-]+/)*?(release|master)/(\d{1,12})", re.I)
# A1, B, AA2, "A1a" and "A1.b" (parts of one track), "LP2-C1", or "LP2-A1" where each record begins at A. A CD or DVD that came with it has other letters, or none.
POSITION = re.compile(r"(?:LP ?(\d*)[-. ]?)?([A-Z]{1,2})(?:[-. ]?(\d+)(.*))?", re.I)


def by(found, printed=False):
    """Who a release or a track is by, "" when it does not tell. By their own names, or as printed: Sinatra at the Sands says only
    "Sinatra", and Shazam's "Frank Sinatra" was not found on it."""
    name = lambda a: a.get("anv") or a.get("name") if printed else a.get("name") or a.get("anv")
    out = "".join(f"{NUMBERED.sub('', str(name(a) or ''))}{',' if a.get('join') == ',' else ' ' + a['join'] if a.get('join') else ''} "
                  for a in found.get("artists") or []).strip(" ,")
    return "Various Artists" if out in ("Various", "Various Artists") else " ".join(out[:500].split())


def printed(release):
    """{who the release or a track is by: what it prints instead}, where that differs."""
    tracks = [t for item in release.get("tracklist") or [] for t in (item, *(item.get("sub_tracks") or []))]
    return {by(one): by(one, True) for one in (release, *tracks) if by(one) != by(one, True)}


def seconds(text):
    """"3:15" or "1:02:03" in seconds, None for anything else."""
    parts = str(text or "").split(":")
    if not 2 <= len(parts) <= 3 or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    total = 0
    for part in parts:
        total = total * 60 + int(part)
    return total or None


def split(release):
    """The sides of a release in the order they play, as sides.split() gives them, with who each song is by: [record, [[title, artist,
    seconds], ...]]; [] when it does not tell."""
    main = by(release)
    main = None if main == "Various Artists" else main or None
    sides, before = {}, None
    tracks = [t for item in release.get("tracklist") or [] for t in ([item] if item.get("position") else item.get("sub_tracks") or [])]
    for track in tracks:
        at = POSITION.fullmatch(str(track.get("position") or "").strip())
        if not at or at[2].upper() in ("CD", "BD", "LP"):
            continue
        side, title, long = (int(at[1] or 0), at[2].upper()), " ".join(str(track.get("title") or "")[:500].replace("`", "\u2019").split()), seconds(track.get("duration"))
        songs = sides.setdefault(side, [])
        if at[4] and before == (side, at[3]):  # another part of the same track
            songs[-1] = [f"{songs[-1][0]} / {title}", songs[-1][1], songs[-1][2] and long and songs[-1][2] + long]
        else:
            songs.append([title, by(track) or main, long])
        before = side, at[3]
    letters = [letter for _, letter in sides]
    again = len(set(letters)) < len(letters)  # each record begins at A; else the letters tell, also when record 1 has A and D
    order = sorted(sides, key=lambda side: (again and side[0], side[1])) if all(len(letter) == 1 for letter in letters) else list(sides)
    # Which record a side is on: a set for a record changer has A and D on one. Its number tells, else the order they are listed in.
    numbers = [number for number, _ in sides]
    told = all(0 < numbers.count(number) <= 2 for number in numbers) and 0 not in numbers
    record = {side: side[0] if told else i // 2 + 1 for i, side in enumerate(sides)}
    return [[record[side], sides[side]] for side in order] if len(order) > 1 else []


def about(found):
    """What tells one pressing from another, from a search result or a whole release."""
    first = lambda value: str((value[0] if isinstance(value, list) else value) or "")[:200] if value else ""
    label = (found.get("labels") or [{}])[0]
    formats = [f for f in found.get("formats") or [] if isinstance(f, dict)]
    disc = next((f for f in formats if f.get("name") == "Vinyl"), formats[0] if formats else {})
    count = str(disc.get("qty") or "")
    kinds = [str(d) for d in [*(disc.get("descriptions") or []), disc.get("text")] if d]
    return {"id": found["id"], "title": " - ".join(filter(None, (found.get("artists") and by(found), NUMBERED.sub("", first(found.get("title")))))), "year": first(found.get("year")), "country": first(found.get("country")),
            "label": first(found.get("label")) or first(label.get("name")), "catno": first(found.get("catno")) or first(label.get("catno")),
            "format": ((f"{count} \u00d7 " if count.isdigit() and int(count) > 1 else "") + ", ".join(kinds))[:200],
            "url": f"https://www.discogs.com/release/{found['id']}"}


def named(artist, title):
    """What to search for to find an album: LPs first, as one can have dozens of EPs. Also without what comes after the name: "The Original
    Soundtrack" is "Original Motion Picture Soundtrack" on another pressing."""
    artist = "" if artist == "Various Artists" else artist
    who, short = {"artist": artist} if artist else {}, re.split(r"[:(]", title)[0].strip()
    return [{"release_title": name, "format": kind} | who for kind in ("LP", "Vinyl") for name in dict.fromkeys(name for name in (title, short) if name)]


def told(number, found):
    """{number, title, artist, printed, sides: as split() gives them} of a release."""
    return dict(number=number, title=str(found.get("title") or "")[:500], artist=by(found), printed=printed(found), sides=split(found), first="")


class Discogs(Account):
    """https://www.discogs.com/developers: a token that everyone finds in their settings there."""
    name, title = "discogs", "Discogs"
    URL = "https://api.discogs.com/"
    TOKEN = re.compile(r"[A-Za-z0-9]{20,80}", re.ASCII)
    WORDS = {401: "Discogs turned down your token. Connect again in Settings.", 404: "Discogs doesn't have that one.",
             429: "Discogs is busy. Try again in a minute."}

    def ask(self, token, path, **query):
        try:
            return self.fetch(self.URL + path + ("?" + urllib.parse.urlencode(query) if query else ""), Authorization=f"Discogs token={token}")
        except urllib.error.HTTPError as error:
            with error:
                if error.code >= 500:
                    raise
                raise Refused(error.code) from None

    async def connect(self, data):
        token = str(data.get("token") or "").strip()
        if not self.TOKEN.fullmatch(token):
            raise ValueError("Copy the token from your Discogs settings.")

        def user():
            try:
                return str(self.ask(token, "oauth/identity")["username"])
            except Refused as error:
                if error.code == 401:
                    return None
                raise
        name = await self.want(user)
        if not name:
            raise ValueError("Discogs doesn't know that token.")
        kept = {"user": name, "token": token}
        self.store(kept)
        self.kept, self.refused = kept, None

    async def asked(self, work):
        """What work(ask) gives; ValueError says in words why there is nothing."""
        kept = self.kept
        if not kept:
            raise ValueError("Connect Discogs in Settings first.")

        def run():
            try:
                found = work(lambda path, **query: self.ask(kept["token"], path, **query))
                self.refused = None
                return found
            except Refused as error:
                if error.code == 401 and self.kept is kept:
                    self.refused = 401
                raise
        return await self.want(run)

    async def find(self, text, artist, title):
        """Pressings on vinyl: of this album, or by what someone typed: the number on the sleeve, a barcode, a link or words."""
        text = (text or "").strip()[:200]
        link, digits = LINK.search(text), re.sub(r"[\s-]", "", text)
        if link and link[1].lower() == "master":
            raise ValueError("That link is for all versions. Open yours on Discogs and copy its link.")
        artist = "" if artist == "Various Artists" else artist
        if not text:
            steps = [named(artist, title), [{"q": f"{artist} {title}".strip()}]]
        else:
            steps = [[{"barcode": digits}] if digits.isdigit() and len(digits) >= 8 else [],
                     # "1989" is an album's name, and the number of other records.
                     [{"release_title": text, "per_page": MOST // 2}, {"catno": text, "per_page": MOST // 2}] if text.isdigit() else [{"catno": text}] if any(c.isdigit() for c in text) else [],
                     [{"q": text}]]

        def work(ask):
            if link:
                return [about(ask(f"releases/{link[2]}"))]
            found = {}
            for step in steps:
                for query in step if not found else ():
                    if len(found) >= MOST:
                        break
                    found |= {one["id"]: about(one) for one in ask("database/search", **{"type": "release", "format": "Vinyl", "per_page": MOST} | query).get("results") or [] if one["id"] not in found}
            return list(found.values())[:MOST]
        return await self.asked(work)

    async def divided(self, artist, title, fits):
        """How this album's records divide its songs: a release (told) for each way there is, the one that most people have first. fits: whether
        one is this album, and tells its sides."""
        def work(ask):
            have = lambda one: (one.get("community") or {}).get("have") or 0
            ways, opened = {}, set()
            for query in named(artist, title):
                if ways:
                    break
                found = {one["id"]: one for one in ask("database/search", **{"type": "release", "per_page": MOST} | query).get("results") or [] if one["id"] not in opened}
                for one in sorted(found.values(), key=have, reverse=True)[:OPENED]:
                    opened.add(one["id"])
                    try:
                        release = told(one["id"], ask(f"releases/{one['id']}"))
                    except Refused as error:
                        if error.code != 404:
                            raise
                        continue
                    if fits(release):
                        way = ways.setdefault(tuple(len(songs) for _, songs in release["sides"]), [0, release])
                        way[0] += have(one)
            return [release for _, release in sorted(ways.values(), key=lambda way: way[0], reverse=True)[:KEPT]]
        return await self.asked(work)

    async def release(self, number, whole=False, instead=""):
        """told() of a release; whole: also first, the year the album came out."""
        def work(ask):
            found = ask(f"releases/{number}")
            out = told(number, found)
            if whole and out["sides"]:
                out["first"] = str(found.get("year") or "")
                if found.get("master_id"):  # all its pressings, of which the first tells
                    with contextlib.suppress(Refused, OSError, ValueError):
                        out["first"] = str(ask(f"masters/{int(found['master_id'])}").get("year") or out["first"])
            return out
        found = await self.asked(work)
        if not found["sides"] or not found["title"]:
            raise ValueError("Discogs doesn't say what's on each side of that one." + instead)
        return found
