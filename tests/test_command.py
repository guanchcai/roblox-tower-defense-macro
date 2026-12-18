"""Tests for the "type" shortcut in commands_from_dict.

Run with:
    python tests/test_command.py
"""
import unittest

from macroapp.macro.command import (DEFAULT_GAP_MS, DEFAULT_HOLD_MS, CommandType,
                                    PressType, commands_from_dict)


def steps(cmds):
    """Commands as short tuples: ("down", "h"), ("up", "h"), ("wait", 50)."""
    out = []
    for cmd in cmds:
        if cmd.type == CommandType.WAIT:
            out.append(("wait", cmd.info.duration))
        else:
            press = "down" if cmd.info.press_type == PressType.DOWN else "up"
            out.append((press, cmd.info.key))
    return out


class TestType(unittest.TestCase):
    def test_each_character_tapped_in_order(self):
        self.assertEqual(steps(commands_from_dict({"type": "type", "text": "ab"})), [
            ("down", "a"), ("wait", DEFAULT_HOLD_MS), ("up", "a"), ("wait", DEFAULT_GAP_MS),
            ("down", "b"), ("wait", DEFAULT_HOLD_MS), ("up", "b"), ("wait", DEFAULT_GAP_MS),
        ])

    def test_hold_and_gap(self):
        cmds = commands_from_dict({"type": "type", "text": "a", "hold": 30, "gap": 120})
        self.assertEqual(steps(cmds), [("down", "a"), ("wait", 30), ("up", "a"), ("wait", 120)])

    def test_capitals_hold_shift(self):
        cmds = commands_from_dict({"type": "type", "text": "Hi", "hold": 1, "gap": 2})
        self.assertEqual(steps(cmds), [
            ("down", "shift"), ("down", "h"), ("wait", 1), ("up", "h"), ("up", "shift"), ("wait", 2),
            ("down", "i"), ("wait", 1), ("up", "i"), ("wait", 2),
        ])

    def test_spaces_digits_and_symbols(self):
        """pyautogui knows these by the character itself (and adds shift for "!")."""
        cmds = commands_from_dict({"type": "type", "text": "a 1!"})
        keys = [key for press, key in steps(cmds) if press == "down"]
        self.assertEqual(keys, ["a", " ", "1", "!"])

    def test_all_commands_are_actions_or_waits(self):
        cmds = commands_from_dict({"type": "type", "text": "Go"})
        self.assertTrue(all(c.type in (CommandType.ACTION, CommandType.WAIT) for c in cmds))

    def test_bad_entries(self):
        bad = [
            ({"type": "type"}, '"type" needs "text"'),
            ({"type": "type", "text": ""}, '"type" needs "text"'),
            ({"type": "type", "text": ["e"]}, '"type" needs "text"'),
            ({"type": "type", "text": True}, "is a bool, but this needs a text or number"),
            ({"type": "type", "text": "aé"}, "unknown key"),
            ({"type": "type", "text": "a", "gap": "x"}, "invalid literal"),
        ]
        for entry, message in bad:
            with self.subTest(entry=entry):
                with self.assertRaises(ValueError) as caught:
                    commands_from_dict(entry)
                self.assertIn(message, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
