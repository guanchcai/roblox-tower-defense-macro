"""Tests for the compiler: if / repeat_until blocks becoming jumps.

Run with:
    python tests/test_compiler.py

Macro files are written to a temporary folder (MACROS_DIR is patched) and
loaded through Macro.load_commands. Conditions are Scripted: each check gives
the next of its "answers". TestPlay plays the result into MockController, so no
real input is sent.
"""
import json
import tempfile
from collections import deque
import time
import unittest
from pathlib import Path
from unittest import mock

import macroapp.log as log
import macroapp.macro.compiler as compiler
import macroapp.macro.loader as macroModule
from fakes import MockController
from macroapp.macro.command import CommandType
from macroapp.macro.condition_registry import CONDITIONS
from macroapp.macro.conditions import Condition
from macroapp.macro.loader import Macro
from macroapp.macro.logical_operations import ConditionNot
from macroapp.macro.player import TaskState


class Scripted(Condition):
    """Gives its "answers" in turn, then the last one forever."""

    def __init__(self, answers):
        super().__init__()
        self.answers = answers
        self.calls = 0

    @classmethod
    def from_entry(cls, entry, game):
        return cls(entry["answers"])

    def is_met(self, variables=None):
        self.calls += 1
        return self.answers[min(self.calls, len(self.answers)) - 1]


def cond(*answers):
    return {"condition": "scripted", "answers": list(answers)}


def wait(ms):
    return {"type": "wait", "duration": ms}


def press(key):
    return {"type": "key", "press": "down", "key": key}


def run(name):
    return {"type": "run", "macro": name}


def if_(condition, then, else_=None):
    entry = {"type": "if", "condition": condition, "then": then}
    if else_ is not None:
        entry["else"] = else_
    return entry


def repeat_until(condition, do):
    return {"type": "repeat_until", "condition": condition, "do": do}


def forever(do):
    return {"type": "forever", "do": do}


class CompilerTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)
        for patcher in (mock.patch.object(macroModule, "MACROS_DIR", self.root),
                        mock.patch.dict(CONDITIONS, {"scripted": Scripted})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.macro = Macro()

    def write(self, name, entries):
        path = self.root / "game" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(entries), encoding="utf-8")

    def load(self, entries, name="main"):
        self.write(name, entries)
        self.macro.load_commands("game", None, name)
        return self.macro.commands

    def load_error(self, entries):
        with self.assertRaises(ValueError) as caught:
            self.load(entries)
        return str(caught.exception)

    def shape(self, commands):
        """Commands as short strings: "wait 1", "jump +2", "jump_if_not +3"."""
        out = []
        for cmd in commands:
            match cmd.type:
                case CommandType.WAIT:
                    out.append(f"wait {cmd.info.duration}")
                case CommandType.JUMP:
                    out.append(f"jump {cmd.info.offset:+d}")
                case CommandType.JUMP_IF_NOT:
                    out.append(f"jump_if_not {cmd.info.offset:+d}")
                case other:
                    out.append(other.name.lower())
        return out


class TestShape(CompilerTest):
    def test_if_else(self):
        cmds = self.load([if_(cond(True), [wait(1)], [wait(2)]), wait(3)])
        self.assertEqual(self.shape(cmds),
                         ["jump_if_not +3", "wait 1", "jump +2", "wait 2", "wait 3"])

    def test_if_without_else(self):
        cmds = self.load([if_(cond(True), [wait(1), wait(2)]), wait(3)])
        self.assertEqual(self.shape(cmds), ["jump_if_not +3", "wait 1", "wait 2", "wait 3"])

    def test_empty_else_is_like_no_else(self):
        self.assertEqual(self.shape(self.load([if_(cond(True), [wait(1)], [])])),
                         ["jump_if_not +2", "wait 1"])

    def test_empty_then(self):
        self.assertEqual(self.shape(self.load([if_(cond(True), [], [wait(2)])])),
                         ["jump_if_not +2", "jump +2", "wait 2"])

    def test_repeat_until(self):
        cmds = self.load([repeat_until(cond(True), [wait(1), wait(2)]), wait(3)])
        self.assertEqual(self.shape(cmds),
                         ["jump_if_not +4", "wait 1", "wait 2", "jump -3", "wait 3"])

    def test_repeat_until_jumps_out_once_met(self):
        """The jump out is taken when "not C" is unmet, i.e. when C is met."""
        [check, *_] = self.load([repeat_until(cond(True), [wait(1)])])
        self.assertIsInstance(check.info.condition, ConditionNot)
        self.assertIsInstance(check.info.condition.cond, Scripted)

    def test_forever(self):
        self.assertEqual(self.shape(self.load([forever([wait(1), wait(2)])])),
                         ["wait 1", "wait 2", "jump -2"])

    def test_empty_forever_waits(self):
        self.assertEqual(self.shape(self.load([forever([])])), [f"wait {compiler.IDLE_MS}", "jump -1"])

    def test_empty_repeat_until(self):
        self.assertEqual(self.shape(self.load([repeat_until(cond(True), [])])),
                         ["jump_if_not +2", "jump -1"])

    def test_if_inside_repeat_until(self):
        cmds = self.load([repeat_until(cond(True), [if_(cond(True), [wait(1)], [wait(2)])])])
        self.assertEqual(self.shape(cmds), [
            "jump_if_not +6",
            "jump_if_not +3", "wait 1", "jump +2", "wait 2",
            "jump -5",
        ])

    def test_run_inside_if_counts_the_whole_file(self):
        self.write("block", [wait(1), {"type": "click", "x": 1, "y": 2}])  # 1 + 3 commands
        cmds = self.load([if_(cond(True), [run("block")]), wait(9)])
        self.assertEqual(self.shape(cmds)[0], "jump_if_not +5")
        self.assertEqual(self.shape(cmds)[-1], "wait 9")

    def test_blocks_from_a_run_file_keep_their_offsets(self):
        """Offsets count from the jump, so a file's loop works wherever it lands."""
        self.write("loop", [repeat_until(cond(True), [wait(1)])])
        cmds = self.load([wait(5), wait(6), run("loop")])
        self.assertEqual(self.shape(cmds),
                         ["wait 5", "wait 6", "jump_if_not +3", "wait 1", "jump -2"])

    def test_shortcuts_still_expand_inside_blocks(self):
        cmds = self.load([if_(cond(True), [{"type": "tap", "key": "e"}])])
        self.assertEqual(self.shape(cmds), ["jump_if_not +4", "action", "wait 50", "action"])

    def test_each_block_gets_its_own_condition(self):
        a, *_ = self.load([if_(cond(True), []), if_(cond(True), [])])
        b = self.macro.commands[1]
        self.assertIsNot(a.info.condition, b.info.condition)


class TestScreen(CompilerTest):
    def test_compiles_in_place(self):
        cmds = self.load([wait(1), {"type": "screen", "screen": "lobby", "do": [wait(2), wait(3)]}, wait(4)])
        self.assertEqual(self.shape(cmds), ["wait 1", "wait 2", "wait 3", "wait 4"])

    def test_buttons_and_readables_inside_get_its_screen(self):
        inside = [
            {"type": "click_text", "button": "play"},
            {"type": "if", "condition": {"condition": "number", "area": "coins"}, "then": [
                {"type": "click", "at": {"reporter": "position_of", "button": "x", "screen": "other"}}]},
            {"type": "screen", "screen": "end", "do": [{"type": "click_text", "button": "next"}]},
            {"type": "wait_until", "condition": "text_visible", "text": "Play"},
        ]
        self.assertEqual(compiler._on_screen(inside, "lobby"), [
            {"type": "click_text", "button": "play", "screen": "lobby"},
            {"type": "if", "condition": {"condition": "number", "area": "coins", "screen": "lobby"}, "then": [
                {"type": "click", "at": {"reporter": "position_of", "button": "x", "screen": "other"}}]},
            {"type": "screen", "screen": "end", "do": [{"type": "click_text", "button": "next"}]},
            {"type": "wait_until", "condition": "text_visible", "text": "Play", "screen": "lobby"},
        ])

    def test_errors_name_the_place_inside(self):
        self.assertEqual(self.load_error([{"type": "screen", "screen": "lobby", "do": [{"type": "clik"}]}]),
                         "main, command 0.do[0] ({'type': 'clik'}): unknown type 'clik'")
        self.assertIn('"screen" needs "screen"', self.load_error([{"type": "screen", "do": []}]))


class TestErrors(CompilerTest):
    def assert_error(self, entries, start):
        message = self.load_error(entries)
        self.assertTrue(message.startswith(start), message)
        return message

    def test_block_settings(self):
        bad = [
            ({"type": "if", "then": []}, '"if" needs "condition"'),
            ({"type": "if", "condition": "scripted", "then": []}, '"if" needs "condition"'),
            ({"type": "if", "condition": cond(True)}, '"if" needs "then": a list of commands'),
            ({"type": "if", "condition": cond(True), "then": wait(1)}, '"if" needs "then"'),
            ({"type": "if", "condition": cond(True), "then": [], "else": wait(1)}, '"if" needs "else"'),
            ({"type": "repeat_until", "condition": cond(True)}, '"repeat_until" needs "do"'),
            ({"type": "repeat_until", "do": []}, '"repeat_until" needs "condition"'),
            ({"type": "forever"}, '"forever" needs "do": a list of commands'),
            ({"type": "if", "condition": {"condition": "nope"}, "then": []}, "unknown condition 'nope'"),
        ]
        for entry, message in bad:
            with self.subTest(entry=entry):
                error = self.assert_error([wait(1), entry], f"main, command 1 ({entry}): ")
                self.assertIn(message, error)

    def test_bad_command_inside_a_block_names_its_place(self):
        self.assert_error([wait(1), if_(cond(True), [wait(1), {"type": "clik"}])],
                          "main, command 1.then[1] ({'type': 'clik'}): unknown type 'clik'")

    def test_deeply_nested(self):
        self.assert_error([repeat_until(cond(True), [if_(cond(True), [], ["oops"])])],
                          "main, command 0.do[0].else[0] ('oops'): expected an object")

    def test_bad_block_inside_a_block(self):
        self.assert_error([if_(cond(True), [{"type": "repeat_until", "do": []}])],
                          "main, command 0.then[0] ({'type': 'repeat_until', 'do': []}): "
                          '"repeat_until" needs "condition"')

    def test_error_in_a_run_inside_a_block(self):
        self.write("block", [{"type": "clik"}])
        self.assert_error([if_(cond(True), [run("block")])],
                          "main, command 0.then[0]: block, command 0 ({'type': 'clik'}): ")

    def test_loop_through_a_block(self):
        message = self.assert_error([if_(cond(True), [run("main")])], "main, command 0.then[0]: ")
        self.assertIn("loop: main > main", message)

    def test_notes_do_nothing(self):
        self.assertEqual(self.shape(self.load([{"type": "note", "text": "lobby first"}, wait(1)])), ["wait 1"])

    def test_made_at_does_nothing_but_has_to_be_a_size_at_the_top(self):
        made_at = {"type": "made_at", "size": "1280x720"}
        self.assertEqual(self.shape(self.load([made_at, wait(1)])), ["wait 1"])
        self.assertIn("needs \"size\"", self.assert_error([{"type": "made_at", "size": "big"}], "main, command 0"))
        self.assertIn("goes at the top", self.assert_error([if_(cond(True), [made_at])], "main, command 0.then[0]"))

    def test_what_has_positions(self):
        has = compiler.has_positions
        self.assertTrue(has([{"type": "click", "x": 5, "y": 5}]))
        self.assertTrue(has([{"type": "setting", "kind": "position", "name": "p", "default": [5, 6]}]))
        self.assertTrue(has([{"type": "click", "at": {"reporter": "add", "of": [
            {"reporter": "position_of", "text": "Captcha"}, [0, 220]]}}]))  # an offset
        self.assertFalse(has([{"type": "type", "text": {"reporter": "add", "of": [3, 4]}}]))  # numbers
        self.assertFalse(has([{"type": "click_text", "screen": "lobby", "button": "play"}, wait(5)]))

    def test_nothing_after_forever_or_stop(self):
        message = self.assert_error([forever([wait(1)]), wait(2)], "main, command 0 (")
        self.assertIn('nothing can come after "forever"', message)
        message = self.assert_error([if_(cond(True), [{"type": "stop"}, wait(2)])], "main, command 0.then[0] (")
        self.assertIn('nothing can come after "stop"', message)

    def test_entry_that_is_not_an_object(self):
        self.assert_error([5], "main, command 0 (5): expected an object")


class TestPlay(CompilerTest):
    def setUp(self):
        super().setUp()
        self.ct = MockController()
        self.macro.player.ct = self.ct
        self.addCleanup(self.macro.player.shutdown)

    def play(self, entries):
        self.load(entries)
        task = self.macro.play_macro()
        end = time.monotonic() + 5
        while task.state != TaskState.DONE:
            if time.monotonic() > end:
                self.fail(f"task stuck in {task.state.name}")
            time.sleep(0.01)
        self.assertIsNone(task.error)
        return [args[0] for _, name, args in self.ct.events if name == "key_down"]

    def test_if_met_runs_then(self):
        self.assertEqual(self.play([if_(cond(True), [press("t")], [press("e")]), press("z")]),
                         ["t", "z"])

    def test_if_unmet_runs_else(self):
        self.assertEqual(self.play([if_(cond(False), [press("t")], [press("e")]), press("z")]),
                         ["e", "z"])

    def test_if_unmet_without_else_skips(self):
        self.assertEqual(self.play([if_(cond(False), [press("t")]), press("z")]), ["z"])

    def test_repeat_until_runs_until_met(self):
        keys = self.play([repeat_until(cond(False, False, True), [press("a")]), press("z")])
        self.assertEqual(keys, ["a", "a", "z"])
        [check, *_] = self.macro.commands
        self.assertEqual(check.info.condition.cond.calls, 3)

    def test_forever_until_its_macro_stops(self):
        self.write("loop", [forever([press("a"), if_(cond(False, False, True), [{"type": "stop"}])])])
        self.assertEqual(self.play([run("loop"), press("z")]), ["a", "a", "a", "z"])

    def test_log_says_which_file(self):
        self.write("sub", [{"type": "set", "name": "coins", "value": 5.0},
                           {"type": "log", "message": {"reporter": "var", "name": "coins"}}])
        with mock.patch.object(log, "_lines", deque()):
            self.play([{"type": "log", "message": "hi"}, run("sub"), {"type": "log", "message": [3, 4]}])
            self.assertEqual([(line["file"], line["message"]) for line in log.since(0)],
                             [("main", "hi"), ("sub", "5"), ("main", "(3, 4)")])
        self.assertIn('"log" needs "message"', self.load_error([{"type": "log"}]))

    def test_repeat_until_already_met_never_runs(self):
        self.assertEqual(self.play([repeat_until(cond(True), [press("a")]), press("z")]), ["z"])

    def test_nested_loops(self):
        # outer runs twice; inner presses "b" until its answers say stop
        inner = repeat_until(cond(False, True, False, False, True), [press("b")])
        keys = self.play([repeat_until(cond(False, False, True), [press("a"), inner])])
        self.assertEqual(keys, ["a", "b", "a", "b", "b"])

    def test_loop_in_a_run_file_after_other_commands(self):
        self.write("loop", [repeat_until(cond(False, False, True), [press("b")])])
        self.assertEqual(self.play([press("a"), press("a"), run("loop"), press("z")]),
                         ["a", "a", "b", "b", "z"])


if __name__ == "__main__":
    unittest.main()
