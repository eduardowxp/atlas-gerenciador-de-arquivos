import unittest

from typeahead import IncrementalSearch, normalize


class TypeAheadLogicTests(unittest.TestCase):
    def test_normalize_ignores_case_accents_and_separators(self):
        self.assertEqual(normalize("Vídeos-de Natal_2025.MP4"), "videosdenatal2025mp4")
        self.assertEqual(normalize("AÇÃO — 02"), "acao02")
        self.assertEqual(normalize(" -_. "), "")

    def test_incremental_narrowing_and_backspace(self):
        names = [
            normalize("Vídeos-de-Natal-2025.mp4"),
            normalize("video-aula.mp4"),
            normalize("foto.png"),
            normalize("Vídeos_de_Natal_extra.mp4"),
        ]
        search = IncrementalSearch(names)
        for char in "videos":
            self.assertTrue(search.feed(char))
        self.assertEqual(search.query, "videos")
        self.assertEqual(search.rows, (0, 3))
        for char in "denatal2":
            self.assertTrue(search.feed(char))
        self.assertEqual(search.normalized, "videosdenatal2")
        self.assertEqual(search.rows, (0,))
        self.assertTrue(search.backspace())
        self.assertEqual(search.rows, (0, 3))
        self.assertEqual(search.query, "videosdenatal")
        while len(search.query) > 1:
            self.assertTrue(search.backspace())
        self.assertEqual(search.query, "v")
        self.assertFalse(search.backspace())
        self.assertFalse(search.backspace())
        self.assertFalse(search.active)

    def test_separators_preserve_matches_and_no_match_recovers(self):
        search = IncrementalSearch([normalize("foto um.png"), normalize("foto dois.png")])
        for char in "foto":
            search.feed(char)
        self.assertEqual(search.rows, (0, 1))
        self.assertTrue(search.feed(" "))
        self.assertTrue(search.feed("-"))
        self.assertEqual(search.query, "foto -")
        self.assertEqual(search.rows, (0, 1))
        self.assertTrue(search.feed("u"))
        self.assertEqual(search.rows, (0,))
        search.reset()
        for char in "zzz":
            search.feed(char)
        self.assertTrue(search.active)
        self.assertEqual(search.rows, ())
        search.backspace()
        self.assertEqual(search.rows, ())
        search.backspace()
        search.backspace()
        self.assertFalse(search.active)
        self.assertFalse(search.feed(" "))
        self.assertFalse(search.active)

    def test_set_index_clears_state(self):
        search = IncrementalSearch([normalize("alfa.txt")])
        search.feed("a")
        self.assertTrue(search.active)
        search.set_index([normalize("beta.txt")])
        self.assertFalse(search.active)
        search.feed("b")
        self.assertEqual(search.rows, (0,))
        self.assertEqual(search.rows, (0,))


if __name__ == "__main__":
    unittest.main()
