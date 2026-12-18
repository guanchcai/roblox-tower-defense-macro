"""Tests for GameProfile.

Run with:
    python tests/test_game_profile.py

Files are written to a temporary folder (MEMORY_DIR is patched), never to
the real data/memory/ folder.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import macroapp.game_profile as gameProfile
from macroapp.vision.area import Area, AreaType
from macroapp.game_profile import GameProfile


def window(x=100, y=50, w=1920, h=1080):
    return Area("Roblox", x, y, w, h, AreaType.READABLE)


def box(x, y, w=120, h=40):
    return Area("found", x, y, w, h, AreaType.READABLE)


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.memory = Path(self._dir.name) / "memory"
        patcher = mock.patch.object(gameProfile, "MEMORY_DIR", self.memory)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._dir.cleanup)

    def profile(self):
        p = GameProfile("tower")
        p.add_button("lobby", "play", "Play")
        p.add_button("lobby", "dungeons", "Dungeons")
        p.add_button("in_game", "play", "Play")
        return p

    def write(self, data, game="tower"):
        self.memory.mkdir(parents=True, exist_ok=True)
        (self.memory / f"{game}.json").write_text(json.dumps(data), encoding="utf-8")


class TestButtons(ProfileTest):
    def test_unseen_button_has_no_position(self):
        self.assertIsNone(self.profile().get_button("lobby", "play", window()))

    def test_unknown_button(self):
        p = self.profile()
        with self.assertRaises(KeyError):
            p.get_button("lobby", "shop", window())
        with self.assertRaises(KeyError):
            p.update_button("lobby", "shop", box(0, 0), window())

    def test_unknown_screen(self):
        p = self.profile()
        with self.assertRaises(KeyError):
            p.text_of("shop_menu", "play")
        with self.assertRaises(KeyError):
            p.get_button("shop_menu", "play", window())

    def test_button_on_other_screen_is_unknown(self):
        with self.assertRaises(KeyError):
            self.profile().text_of("in_game", "dungeons")

    def test_button_needs_screen_name_and_text(self):
        p = GameProfile("tower")
        for args in (("", "play", "Play"), ("lobby", "", "Play"), ("lobby", "play", "")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                p.add_button(*args)

    def test_position_round_trip_in_screen_coordinates(self):
        p = self.profile()
        p.update_button("lobby", "play", box(900, 700), window(x=100, y=50))
        found = p.get_button("lobby", "play", window(x=100, y=50))
        self.assertEqual(found, Area("play", 900, 700, 120, 40, AreaType.READABLE_BUTTON, "Play"))

    def test_position_stored_relative_to_window(self):
        p = self.profile()
        p.update_button("lobby", "play", box(900, 700), window(x=100, y=50))
        self.assertEqual(p.positions["1920x1080"]["lobby"]["play"],
                         {"x": 800, "y": 650, "w": 120, "h": 40})

    def test_position_follows_window_when_it_moves(self):
        p = self.profile()
        p.update_button("lobby", "play", box(900, 700), window(x=100, y=50))
        found = p.get_button("lobby", "play", window(x=5040, y=40))
        self.assertEqual((found.x, found.y), (5040 + 800, 40 + 650))

    def test_positions_kept_per_window_size(self):
        p = self.profile()
        p.update_button("lobby", "play", box(900, 700), window(w=1920, h=1080))
        self.assertIsNone(p.get_button("lobby", "play", window(w=1280, h=720)))
        p.update_button("lobby", "play", box(500, 400), window(w=1280, h=720))
        self.assertEqual(p.get_button("lobby", "play", window(w=1920, h=1080)).x, 900)
        self.assertEqual(p.get_button("lobby", "play", window(w=1280, h=720)).x, 500)

    def test_positions_kept_per_screen(self):
        p = self.profile()
        p.update_button("lobby", "play", box(900, 700), window())
        self.assertIsNone(p.get_button("in_game", "play", window()))
        p.update_button("in_game", "play", box(150, 1000), window())
        self.assertEqual(p.get_button("lobby", "play", window()).x, 900)
        self.assertEqual(p.get_button("in_game", "play", window()).x, 150)

    def test_update_replaces_old_position(self):
        p = self.profile()
        p.update_button("lobby", "play", box(900, 700), window())
        p.update_button("lobby", "play", box(300, 200), window())
        self.assertEqual(p.get_button("lobby", "play", window()).x, 300)

    def test_changing_text_keeps_position(self):
        p = self.profile()
        p.update_button("lobby", "play", box(900, 700), window())
        p.add_button("lobby", "play", "Play!")
        self.assertEqual(p.get_button("lobby", "play", window()).content, "Play!")

    def test_same_text_different_names(self):
        p = self.profile()
        p.add_button("lobby", "play_again", "Play")
        p.update_button("lobby", "play", box(900, 700), window())
        p.update_button("lobby", "play_again", box(100, 100), window())
        self.assertEqual(p.get_button("lobby", "play", window()).x, 900)
        self.assertEqual(p.get_button("lobby", "play_again", window()).x, 100)


class TestRemove(ProfileTest):
    def test_remove_button_and_its_positions(self):
        p = self.profile()
        p.update_button("lobby", "play", box(300, 200), window())
        p.remove_button("lobby", "play")
        self.assertEqual(p.buttons, {"lobby": {"dungeons": "Dungeons"}, "in_game": {"play": "Play"}})
        self.assertEqual(p.positions, {"1920x1080": {}})

    def test_remove_last_button_removes_its_screen(self):
        p = self.profile()
        p.remove_button("in_game", "play")
        self.assertNotIn("in_game", p.buttons)

    def test_remove_unknown_button(self):
        with self.assertRaises(KeyError):
            self.profile().remove_button("lobby", "nope")

    def test_remove_readable_at_every_size(self):
        p = self.profile()
        p.set_readable("in_game", "coins", box(10, 10), window())
        p.set_readable("in_game", "coins", box(10, 10), window(w=1280, h=720))
        p.set_readable("in_game", "wave", box(10, 60), window())
        p.remove_readable("in_game", "coins")
        self.assertFalse(p.has_readable("in_game", "coins"))
        self.assertTrue(p.has_readable("in_game", "wave"))
        with self.assertRaises(KeyError):
            p.remove_readable("in_game", "coins")


class TestSaveLoad(ProfileTest):
    def test_missing_file_gives_empty_profile(self):
        p = GameProfile.load("new_game")
        self.assertEqual((p.buttons, p.positions), ({}, {}))

    def test_save_then_load(self):
        p = self.profile()
        p.update_button("lobby", "play", box(900, 700), window())
        p.update_button("in_game", "play", box(150, 1000), window())
        p.save()

        loaded = GameProfile.load("tower")
        self.assertEqual(loaded.buttons, p.buttons)
        self.assertEqual(loaded.positions, p.positions)
        for screen in ("lobby", "in_game"):
            self.assertEqual(loaded.get_button(screen, "play", window()),
                             p.get_button(screen, "play", window()))

    def test_save_creates_folder_and_leaves_no_temp_file(self):
        self.profile().save()
        self.assertEqual([f.name for f in self.memory.iterdir()], ["tower.json"])

    def test_save_overwrites(self):
        p = self.profile()
        p.save()
        p.add_button("game_end", "next", "Next")
        p.save()
        self.assertEqual(GameProfile.load("tower").text_of("game_end", "next"), "Next")

    def test_hand_written_file_without_positions(self):
        self.write({"buttons": {"lobby": {"play": "Play"}}})
        p = GameProfile.load("tower")
        self.assertEqual(p.text_of("lobby", "play"), "Play")
        self.assertIsNone(p.get_button("lobby", "play", window()))

    def test_bad_files_name_the_file(self):
        good_box = {"x": 1, "y": 1, "w": 1, "h": 1}
        bad = [
            "not json",
            [1, 2, 3],
            {"buttons": {"lobby": {"play": ""}}},
            {"buttons": {"play": "Play"}},  # no screen level
            {"buttons": {}, "positions": {"1920x1080": {"lobby": {"play": good_box}}}},
            {"buttons": {"lobby": {"play": "Play"}},
             "positions": {"1920x1080": {"in_game": {"play": good_box}}}},
            {"buttons": {"lobby": {"play": "Play"}},
             "positions": {"1920x1080": {"lobby": {"play": {"x": 1}}}}},
        ]
        for data in bad:
            with self.subTest(data=data):
                self.memory.mkdir(parents=True, exist_ok=True)
                path = self.memory / "tower.json"
                path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError) as caught:
                    GameProfile.load("tower")
                self.assertIn("tower.json", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
