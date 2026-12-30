"""What people type to find an album to save (regroup.to_save): exactly, then what comes near, barcodes and links."""
import types
import unittest

from backend import regroup
from backend.albums import MusicBrainz

RUMOURS, SINGLE, TAPE, FOUR, YEAR, LIVE = (f"{n}0000000-0000-4000-8000-000000000000" for n in range(1, 7))


def group(group_id, title, artist, count, year="", kind="Album", also=(), status="Official"):
    return {"id": group_id, "title": title, "artist-credit": [{"name": artist}], "count": count, "first-release-date": year,
            "primary-type": kind, "secondary-types": list(also), "releases": [{"status": status}]}


class FindTest(unittest.TestCase):
    def find(self, text, exact=(), near=(), barcodes=(), **more):
        """The answer; self.asked has what was asked for it: path, query."""
        self.asked = []

        def get(path, **query):
            self.asked.append((path, query.get("query", "")))
            if path == "release":
                return {"releases": [{"release-group": {"id": i}} for i in barcodes]}
            if path != "release-group":
                return group(path.split("/")[1], "Rumours", "Fleetwood Mac", 83, "1977-02-04")
            return {"release-groups": list(exact if "status:official AND" in query["query"] else near)}
        library = MusicBrainz(interval=0)
        library.saved, library.aside = types.SimpleNamespace(get=lambda group_id: None), lambda wanted: types.SimpleNamespace(get=get, about=lambda i: get(f"release-group/{i}"))
        return regroup.to_save(library, text, **more)

    def titles(self, *args, **more):
        return [(a["title"], a["type"]) for a in self.find(*args, **more)["albums"]]

    def test_the_exact_search_comes_first_and_is_enough(self):
        found = self.find("rumours", exact=[group(RUMOURS, "Rumours", "Fleetwood Mac", 83, "1977-02-04")])
        self.assertEqual((found["loose"], found["more"], found["albums"][0]["year"], len(self.asked)), (False, False, "1977", 1))

    def test_ten_of_more_are_said_to_be_ten(self):
        many = [group(f"{n:08}-0000-4000-8000-000000000000", f"Christmas {n}", "x", 1) for n in range(11)]
        found = self.find("christmas", exact=many)
        self.assertEqual((len(found["albums"]), found["more"]), (10, True))
        self.assertFalse(self.find("christmas", exact=many[:10])["more"])

    def test_words_about_the_copy_and_mistakes(self):
        rumours, live = group(RUMOURS, "Rumours", "Fleetwood Mac", 83, "1977-02-04"), group(LIVE, "Fleetwood Mac Live", "Someone", 99)
        for text in ("fleetwod mac rumours", "rumors fleetwood mac", "Fleetwood Mac Rumours LP", "rumours fleetwood mac remastered vinyl 1977",
                     "Rumours (50th Anniversary Edition) Fleetwood Mac"):
            found = self.find(text, near=[live, rumours])
            self.assertEqual(([a["title"] for a in found["albums"]], found["loose"], len(self.asked)), (["Rumours"], True, 2), text)
            self.assertNotRegex(self.asked[1][1], "vinyl|lp|remastered|50th|anniversary")

    def test_words_about_the_copy_can_be_the_title(self):
        self.assertEqual(self.titles("Vinyl", near=[group(LIVE, "Vinyl", "Dramarama", 3)]), [("Vinyl", "")])
        self.assertIn("releasegroup:(vinyl^3 vinyl~1)", self.asked[1][1])

    def test_a_number_a_slash_and_a_year(self):
        self.assertEqual(self.titles("led zepplin 4", near=[group(YEAR, "Led Zeppelin", "Led Zeppelin", 99), group(FOUR, "[Led Zeppelin IV]", "Led Zeppelin", 88)]), [("[Led Zeppelin IV]", "")])
        self.assertEqual(self.titles("acdc back in blck", near=[group(FOUR, "Back in Black", "AC/DC", 62)]), [("Back in Black", "")])
        found = self.titles("taylor swift 1989 vinyl", near=[group(LIVE, "Fearless", "Taylor Swift", 111, "2008"), group(YEAR, "1989", "Taylor Swift", 97, "2014")])
        self.assertEqual(found[0], ("1989", ""))

    def test_singles_and_bootlegs_are_named_as_such(self):
        near = [group(SINGLE, "Blue Monday", "New Order", 6, kind="Single"), group(TAPE, "Blue Monday Live", "New Order", 1, also=["Live"], status="Bootleg")]
        remix = [group(LIVE, "Blue Monday remix", "New Order", 1, kind="EP")]
        self.assertEqual(self.titles("blue monday new order", exact=remix, near=near), [("Blue Monday remix", "EP")])
        self.assertEqual(self.titles("blue monday new order", exact=remix, near=near, wide=True), [("Blue Monday", "Single"), ("Blue Monday Live", "Live, Bootleg")])
        self.assertEqual(len(self.asked), 1)

    def test_nothing_is_better_than_anything(self):
        self.assertEqual(self.titles("the qwertyzxc", near=[group(LIVE, "The Best", "Someone", 90)]), [])
        self.assertEqual((self.titles("  ?"), self.asked), ([], []))

    def test_so_many_words_fit_in_one_question(self):
        self.find("simon and garfunkle bridge over trouble water")
        self.assertEqual(self.asked[1][1].count("garfunkle~2"), 2)  # title and artist; MusicBrainz refuses more than about 1,000 words
        self.find("kind of blu miles davis")
        self.assertEqual(self.asked[1][1].count("blu~1"), 4)

    def test_a_barcode_or_a_link_is_looked_up_as_it_is(self):
        for text in ("0 75992 73132 4", "0075992731324", "075992-731324"):
            found = self.find(text, barcodes=[RUMOURS, RUMOURS], wide=True)
            self.assertEqual(([a["title"] for a in found["albums"]], found["loose"], len(self.asked)), (["Rumours"], False, 2))
        self.assertEqual((self.find("999999999999")["albums"], len(self.asked)), ([], 1))
        self.assertEqual(self.titles(f"https://musicbrainz.org/release-group/{RUMOURS}", wide=True), [("Rumours", "")])


if __name__ == "__main__":
    unittest.main()
