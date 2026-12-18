"""Tests for textMatch.find_phrase: finding a button's text among OCR boxes.

Run with:
    python tests/test_text_match.py
"""
import unittest

from macroapp.vision.area import Area, AreaType
from macroapp.vision.text_match import find_phrase, squash


def box(text, x, y=100, w=None, h=40):
    return Area(text, x, y, w if w is not None else 20 * len(text), h, AreaType.READABLE, text)


def found_texts(boxes, wanted):
    return [a.content for a in find_phrase(boxes, wanted)]


class TestSquash(unittest.TestCase):
    def test_words_run_together_lowercase(self):
        self.assertEqual(squash("Summer Event!"), "summerevent")
        self.assertEqual(squash("  Waiting for Players: 0/1 "), "waitingforplayers01")
        self.assertEqual(squash("!!"), "")


class TestOneBox(unittest.TestCase):
    def test_exact(self):
        self.assertEqual(found_texts([box("Play", 0)], "Play"), ["Play"])

    def test_case_punctuation_and_spacing_ignored(self):
        for read in ("PLAY", "play!", "Play >", "  Play  "):
            with self.subTest(read=read):
                self.assertEqual(len(find_phrase([box(read, 0)], "Play")), 1)
        for read in ("SummerEvent", "Summer  Event", "summer event!"):
            with self.subTest(read=read):
                self.assertEqual(len(find_phrase([box(read, 0)], "Summer Event")), 1)

    def test_whole_words_only(self):
        for read in ("Replay", "Players", "Display", "Playing now"):
            with self.subTest(read=read):
                self.assertEqual(find_phrase([box(read, 0)], "Play"), [])

    def test_numbers_are_whole_words_too(self):
        self.assertEqual(find_phrase([box("Wave 10", 0)], "Wave 1"), [])
        self.assertEqual(len(find_phrase([box("Wave 1 of 10", 0)], "Wave 1")), 1)

    def test_other_words_around_it(self):
        for read in ("Summer Event NEW", "Join the Summer Event", "Go: Summer Event!"):
            with self.subTest(read=read):
                self.assertEqual(found_texts([box(read, 0)], "Summer Event"), ["Summer Event"])

    def test_area_is_just_the_matched_words(self):
        # 20 px per character: "Summer Event" is characters 9-21 of "Join the Summer Event"
        [area] = find_phrase([box("Join the Summer Event", 100)], "Summer Event")
        self.assertEqual((area.x, area.w), (100 + 9 * 20, 12 * 20))
        self.assertEqual((area.y, area.h), (100, 40))

    def test_words_out_of_order_or_apart(self):
        self.assertEqual(find_phrase([box("Event Summer", 0)], "Summer Event"), [])
        self.assertEqual(find_phrase([box("Summer Hunt Event", 0)], "Summer Event"), [])

    def test_nothing_wanted(self):
        self.assertEqual(find_phrase([box("Play", 0)], "!!"), [])
        self.assertEqual(find_phrase([], "Play"), [])


class TestSeveralBoxes(unittest.TestCase):
    def test_split_words_joined(self):
        summer, event = box("Summer", 100, w=120), box("Event", 235, y=102, w=100)
        [area] = find_phrase([event, summer], "Summer Event")
        self.assertEqual(area.content, "Summer Event")
        self.assertEqual((area.x, area.y, area.w, area.h), (100, 100, 235, 42))

    def test_phrase_inside_neighbouring_boxes(self):
        left, right = box("Join Summer", 100, w=220), box("Event now", 330, w=180)
        [area] = find_phrase([left, right], "Summer Event")
        self.assertEqual(area.content, "Summer Event")
        self.assertEqual(area.x, 100 + 5 * 20)          # "Summer" starts at character 5
        self.assertEqual(area.x + area.w, 330 + 5 * 20)  # "Event" ends at character 5

    def test_not_joined_across_lines_gaps_or_backwards(self):
        layouts = {
            "different lines": [box("Summer", 100), box("Event", 100, y=160)],
            "next line, to the right": [box("Summer", 100), box("Event", 230, y=160)],
            "far apart": [box("Summer", 100), box("Event", 400)],
            "wrong order": [box("Event", 100), box("Summer", 210)],
        }
        for name, boxes in layouts.items():
            with self.subTest(name):
                self.assertEqual(find_phrase(boxes, "Summer Event"), [])

    def test_every_match_found_once(self):
        boxes = [box("Play", 100), box("Play", 100, y=300), box("Summer", 400), box("Event", 530)]
        self.assertEqual(len(find_phrase(boxes, "Play")), 2)
        self.assertEqual(len(find_phrase(boxes, "Summer Event")), 1)


def loose_texts(boxes, wanted):
    return [a.content for a in find_phrase(boxes, wanted, loose=True)]


class TestLoose(unittest.TestCase):
    def test_misread_letters(self):
        for read in ("lay", "Plav", "Plays", "PIay"):
            with self.subTest(read=read):
                self.assertEqual(loose_texts([box(read, 0)], "Play"), [read])
                self.assertEqual(found_texts([box(read, 0)], "Play"), [])  # not when exact

    def test_still_whole_words(self):
        self.assertEqual(loose_texts([box("Replay", 0), box("Players", 200)], "Play"), [])

    def test_one_typo_per_four_letters(self):
        self.assertEqual(loose_texts([box("Sumer Evnt", 0)], "Summer Event"), ["Sumer Evnt"])  # 2 of 11
        self.assertEqual(loose_texts([box("Sumr Evnt", 0)], "Summer Event"), [])            # 3 of 11

    def test_short_words_stay_exact(self):
        self.assertEqual(loose_texts([box("On", 0)], "OK"), [])

    def test_exact_first(self):
        self.assertEqual(loose_texts([box("lay", 0), box("Play", 200)], "Play"), ["Play", "lay"])

    def test_split_boxes_with_a_typo(self):
        self.assertEqual(loose_texts([box("Sumer", 0), box("Event", 110)], "Summer Event"), ["Sumer Event"])


class TestSymbols(unittest.TestCase):
    """Text with no letters or digits, like a "?" button."""

    def test_box_reading_just_it(self):
        self.assertEqual(found_texts([box("Play", 0), box("?", 200)], "?"), ["?"])

    def test_full_width_and_spaces(self):
        self.assertEqual(found_texts([box(" ？ ", 200)], "?"), [" ？ "])

    def test_not_inside_other_text(self):
        self.assertEqual(found_texts([box("Why?", 0), box("??", 200)], "?"), [])

    def test_nothing_at_all_matches_nothing(self):
        self.assertEqual(found_texts([box(" ", 0)], " "), [])


if __name__ == "__main__":
    unittest.main()
