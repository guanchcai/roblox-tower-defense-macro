"""Tests for the "and", "or" and "not" conditions.

Run with:
    python tests/test_logic.py

Parts are Fixed conditions that count how often they're checked, so the tests
can see that "and" / "or" stop as soon as the answer is known (each real check
can be a slow screen read).
"""
import unittest

from macroapp.macro.command import CommandType, commands_from_dict
from macroapp.macro.condition_registry import CONDITIONS, condition_from_entry
from macroapp.macro.conditions import Condition
from macroapp.macro.logical_operations import ConditionAnd, ConditionNot, ConditionOr


class Fixed(Condition):
    """Always gives `answer`, and counts its checks."""

    def __init__(self, answer, name="x"):
        super().__init__()
        self.answer = answer
        self.name = name
        self.checks = 0

    def is_met(self, variables=None):
        self.checks += 1
        return self.answer

    def __str__(self):
        return self.name


ALWAYS = {"condition": "always"}
NEVER = {"condition": "not", "of": ALWAYS}


class TestIsMet(unittest.TestCase):
    def test_and(self):
        for a, b in [(True, True), (True, False), (False, True), (False, False)]:
            with self.subTest(a=a, b=b):
                self.assertEqual(ConditionAnd(Fixed(a), Fixed(b)).is_met(), a and b)

    def test_or(self):
        for a, b in [(True, True), (True, False), (False, True), (False, False)]:
            with self.subTest(a=a, b=b):
                self.assertEqual(ConditionOr(Fixed(a), Fixed(b)).is_met(), a or b)

    def test_not(self):
        self.assertFalse(ConditionNot(Fixed(True)).is_met())
        self.assertTrue(ConditionNot(Fixed(False)).is_met())

    def test_and_stops_at_first_false(self):
        right = Fixed(True)
        self.assertFalse(ConditionAnd(Fixed(False), right).is_met())
        self.assertEqual(right.checks, 0)

    def test_or_stops_at_first_true(self):
        right = Fixed(False)
        self.assertTrue(ConditionOr(Fixed(True), right).is_met())
        self.assertEqual(right.checks, 0)

    def test_checks_again_every_time(self):
        """Nothing is remembered between checks: the screen may have changed."""
        part = Fixed(True)
        cond = ConditionNot(part)
        cond.is_met()
        cond.is_met()
        self.assertEqual(part.checks, 2)


class TestStr(unittest.TestCase):
    def test_nested(self):
        cond = ConditionNot(ConditionOr(Fixed(True, "victory"),
                                        ConditionAnd(Fixed(True, "defeat"), Fixed(True, "replay"))))
        self.assertEqual(str(cond), "not (victory or (defeat and replay))")


class TestFromEntry(unittest.TestCase):
    def test_registered(self):
        self.assertIs(CONDITIONS["and"], ConditionAnd)
        self.assertIs(CONDITIONS["or"], ConditionOr)
        self.assertIs(CONDITIONS["not"], ConditionNot)

    def test_builds_the_tree(self):
        cond = condition_from_entry({"condition": "and", "of": [ALWAYS, NEVER]})
        self.assertIsInstance(cond, ConditionAnd)
        self.assertIs(type(cond.left), Condition)
        self.assertIsInstance(cond.right, ConditionNot)
        self.assertFalse(cond.is_met())

    def test_deeply_nested(self):
        entry = {"condition": "or", "of": [NEVER, {"condition": "not", "of": NEVER}]}
        self.assertTrue(condition_from_entry(entry).is_met())

    def test_bad_entries(self):
        bad = [
            ({"condition": "and"}, '"and" needs "of": a list of two conditions'),
            ({"condition": "or", "of": ALWAYS}, '"or" needs "of": a list of two conditions'),
            ({"condition": "and", "of": [ALWAYS]}, "a list of two"),
            ({"condition": "and", "of": [ALWAYS, ALWAYS, ALWAYS]}, "a list of two"),
            ({"condition": "not"}, '"not" needs "of": one condition'),
            ({"condition": "not", "of": [ALWAYS]}, '"not" needs "of": one condition'),
            ({"condition": "and", "of": [ALWAYS, "always"]}, "expected a condition like"),
            ({"condition": "and", "of": [ALWAYS, {"condition": "nope"}]}, "unknown condition 'nope'"),
            ({"condition": "not", "of": {"screen": "lobby"}}, "unknown condition None"),
        ]
        for entry, message in bad:
            with self.subTest(entry=entry):
                with self.assertRaises(ValueError) as caught:
                    condition_from_entry(entry)
                self.assertIn(message, str(caught.exception))

    def test_child_errors_reach_the_macro_file(self):
        """A bad part deep inside reports through wait_until as a ValueError."""
        entry = {"type": "wait_until", "max_duration": 10,
                 "condition": "not", "of": {"condition": "button_visible"}}
        with self.assertRaises(ValueError) as caught:
            commands_from_dict(entry)
        self.assertIn("button_visible", str(caught.exception))

    def test_in_a_wait_until(self):
        [cmd] = commands_from_dict({"type": "wait_until", "max_duration": 10,
                                    "condition": "or", "of": [NEVER, ALWAYS]})
        self.assertEqual(cmd.type, CommandType.WAIT_UNTIL)
        self.assertTrue(cmd.info.condition.is_met())


if __name__ == "__main__":
    unittest.main()
