import heapq
import itertools
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from enum import Enum, auto
from typing import Callable

from macroapp.input.controller import Controller
from macroapp import log
from macroapp.macro.command import (ActionCommand, Command, CommandType, Event, InputType,
                                    JumpIfNot, LogLine, MacroBody, PressType, SetVar, TypeVar,
                                    WaitCommand, WaitUntil, type_commands)
from macroapp.macro.conditions import CutOff, background
from macroapp.macro.reporter import NotFound, NotSet

POLL_INTERVAL = 0.1  # seconds between checks of a wait-until condition, and of events

# After an event has played, no event is checked for this long: what it clicked
# away may still be fading out, and would set it off again
EVENT_REST = 1.0  # seconds

# Waits count from where the macro should be (Task.clock), so the few ms each
# wake-up is late don't add up. But if the macro falls further behind than this
# (something stalled), it carries on from now instead of rushing through the next
# waits to catch up, which would shrink a tap's hold to nothing.
MAX_CATCH_UP = 0.05  # seconds

def now():
    return time.monotonic()

class TaskState(Enum):
    READY = auto()
    RUNNING = auto()
    SLEEPING = auto()
    BLOCKED = auto()
    PAUSED = auto()
    DONE = auto()

@dataclass(eq=False)
class Frame:
    """Where to carry on once the commands being played end."""
    cmds: list
    pc: int
    # Playing a macro file (a MACRO command): its events
    events: list | None = None
    # Playing an event: the frame of the file it belongs to, and what it interrupted
    scope: "Frame | None" = None
    state: "TaskState | None" = None        # SLEEPING or BLOCKED; None if it was between commands
    remaining: float | None = None          # seconds left on that wait
    saved: dict = field(default_factory=dict)  # the task's INTERRUPTED fields

# The Task fields an event starts without, and gives back when it ends
INTERRUPTED = {"current": None, "wait": None, "jump": None, "jump_at": 0, "setting": None,
               "held_keys": {}, "mouse_down_at": None}

@dataclass(eq=False)
class Task:
    cmds: list
    pc: int = 0
    state: TaskState = TaskState.READY
    wait: WaitUntil | None = None
    jump: JumpIfNot | None = None           # the jump_if_not whose check is running, if any
    jump_at: int = 0                        # ...and where it is, which its offset counts from
    setting: SetVar | None = None           # the set whose value is being worked out, if any
    not_found: str | None = None            # ...and what its last try couldn't find
    variables: dict = field(default_factory=dict)  # what "set" stored, by name
    current: Command | None = None          # the command being played, or waited on
    # Frames to go back to when the current list ends. Besides macro files and
    # events, "type" with a reporter types its text as a list of key presses
    stack: list = field(default_factory=list)
    watching: bool = False                  # an event is being checked, or will be soon
    pending: tuple | None = None            # (its file's frame, event) that's met but hasn't started
    event_turn: int = 0                     # events are checked in turn, one at a time
    cut_off: bool = False                   # the last event check gave way to the macro's reads
    event_rest: float = 0.0                 # no event is checked before this
    deadline: float | None = None
    clock: float = 0.0                      # when the macro should be now; waits count from here
    result: bool | None = None
    timers: list = field(default_factory=list)
    remaining: float | None = None          # seconds left on its wait, saved while PAUSED
    paused_from: TaskState | None = None    # SLEEPING or BLOCKED, to go back to on resume
    checking: bool = False                  # a condition check is running on a worker
    check_id: int = 0                       # which check is the current one; older ones are ignored
    error: str | None = None                # why the macro stopped early, if it did
    # What the macro is holding down, so pause / stop can let go of it
    held_keys: dict = field(default_factory=dict)   # keys down, in order (a dict as an ordered set)
    mouse_down_at: tuple | None = None              # where on the screen the mouse button went down, if it's down


@dataclass(order=True)
class Timer:
    time: float
    seq: int
    task: Task = field(compare=False)
    action: Callable[[], None] = field(compare=False)
    cancelled: bool = field(default=False, compare=False)


# Inbox messages
@dataclass
class Play:
    task: Task

@dataclass
class CheckDone:
    task: Task
    check_id: int
    result: bool | None
    error: BaseException | None = None

@dataclass
class EventChecked:
    task: Task
    scope: Frame
    event: Event
    result: bool | None
    error: BaseException | None = None

@dataclass
class Pause:
    pass

@dataclass
class Resume:
    pass

@dataclass
class Stop:
    pass

@dataclass
class Shutdown:
    pass

class MacroPlayer():
    def __init__(self, check_workers=2):
        self.ct = Controller()        # user input simulator
        self.inbox = queue.Queue()
        self.task: Task | None = None # current macro
        self.timers = []              # heap of Timer; with one macro it holds at most three live
                                      # timers: a wait-until's timeout, its next re-check and
                                      # the next check of an event
        self._seq = itertools.count()
        self.pool = ThreadPoolExecutor(max_workers=check_workers, thread_name_prefix="check")
        self._running = False
        self._thread = None

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self.run, name="scheduler", daemon=True)
        self._thread.start()

    def is_running(self):
        """Whether the scheduler thread is alive (False before start, after
        shutdown, or if it crashed)."""
        return self._thread is not None and self._thread.is_alive()

    def play(self, cmds) -> Task:
        task = Task(list(cmds))
        self.inbox.put(Play(task))
        return task

    def shutdown(self):
        self.inbox.put(Shutdown())
        if self._thread is not None:
            self._thread.join()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def run(self):
        while self._running:
            # Take the timers due now, then fire them. A timer added while firing
            # (a loop's 0 s yield) waits for the next round, after the inbox has
            # been read: otherwise a loop would keep this inner part busy forever
            # and pause / stop would never get through
            due = []
            while len(self.timers) > 0 and (self.timers[0].time <= now() or self.timers[0].cancelled):
                due.append(heapq.heappop(self.timers))
            for timer in due:
                if not timer.cancelled:  # an earlier one in this round may have cancelled it
                    timer.action()

            try:
                msg = self.inbox.get(timeout=self._time_until_next_timer())   # sleeps until a message arrives OR the timeout runs out
            except queue.Empty:
                continue                                      # timed out: no message, so go round and fire timers
            self._handle(msg)

    # pause, resume and stop can be called from any thread (e.g. a hotkey
    # listener), so they only post a message; the scheduler thread does the work
    def pause(self):
        self.inbox.put(Pause())

    def resume(self):
        self.inbox.put(Resume())

    def stop(self):
        self.inbox.put(Stop())

    def _handle(self, msg):
        match msg:
            case Play(task):
                self._stop()  # otherwise the old macro's timers could still wake it
                self.task = task
                task.clock = now()
                self._make_ready(task)
            case CheckDone(task, check_id, result, error):
                if check_id == task.check_id:  # else it's from a wait that already ended
                    self._on_check_done(task, result, error)
            case EventChecked(task, scope, event, result, error):
                self._on_event_checked(task, scope, event, result, error)
            case Pause():
                self._pause()
            case Resume():
                self._resume()
            case Stop():
                self._stop()
            case Shutdown():
                self._stop()  # lets go of anything the macro is holding down
                self._running = False

    def _add_timer(self, task, when, action):
        """Adds a timer to the timer list, for what the macro is waiting on"""
        timer = self._push_timer(task, when, action)
        task.timers.append(timer)
        return timer

    def _push_timer(self, task, when, action):
        """Adds a timer that _cancel_timers leaves alone"""
        timer = Timer(when, next(self._seq), task, action)
        heapq.heappush(self.timers, timer)
        return timer

    def _cancel_timers(self, task):
        """Cancel all timers"""
        for timer in task.timers:
            timer.cancelled = True
        task.timers.clear()

    def _time_until_next_timer(self):
        """Gets the time until the soonest scheduled timer, 0 if overdue"""
        while self.timers:
            timer = self.timers[0]
            if timer.cancelled:
                heapq.heappop(self.timers)
                continue
            
            return max(timer.time - now(), 0)

        return None

    def _make_ready(self, task: Task):
        """Puts the macro thread to be ready"""
        task.state = TaskState.READY
        self._run_task(task)

    def _run_task(self, task: Task):
        task.state = TaskState.RUNNING
        while task.state == TaskState.RUNNING:
            if task.pc == len(task.cmds):
                if task.stack:  # the end of a sub-list: back to where it was made
                    self._end_frame(task)
                    continue
                self._release_held(task)  # a macro that ends holding a key down: let go
                task.state = TaskState.DONE
                break

            if task.pending is not None and not task.cmds[task.pc].joined:
                self._start_event(task)
                continue

            here = task.pc
            task.current = task.cmds[here]
            # Set straight away, even if the command just put the task to sleep:
            # it wakes up at task.pc, so a wait that didn't move it on would run again
            task.pc = self._play_command(task, task.current)

            if task.pc <= here and task.state == TaskState.RUNNING:
                self._yield(task)  # went back: a loop

    def _yield(self, task: Task):
        """Lets the scheduler read its inbox before the task carries on.

        Every pass of a loop goes through here, so a loop with no waits in it
        (only key presses) can't keep the scheduler busy forever and miss
        pause and stop. It's a 0 s sleep, so pausing it works like any sleep.
        """
        task.state = TaskState.SLEEPING
        task.deadline = now()
        self._add_timer(task, task.deadline, lambda: self._make_ready(task))

    def _play_command(self, task: Task, cmd: Command) -> int:
        """Plays one command and returns the index of the next one to play."""
        match cmd.type:
            case CommandType.ACTION:
                self._play_action(task, cmd.info)
            case CommandType.WAIT:
                self._wait(cmd.info)
            case CommandType.WAIT_UNTIL:
                self._wait_cond(cmd.info)
            case CommandType.JUMP:
                return self._checked_target(task, task.pc, task.pc + cmd.info.offset)
            case CommandType.JUMP_IF_NOT:
                # Carries on to the next command unless the check says otherwise:
                # _on_jump_check_done moves pc to the target then
                self._jump_check(task, cmd.info)
            case CommandType.SET:
                self._set_check(task, cmd.info)
            case CommandType.TYPE:
                return self._type_variable(task, cmd.info)
            case CommandType.MACRO:
                return self._start_macro(task, cmd.info)
            case CommandType.STOP:
                return self._leave_macro(task)
            case CommandType.LOG:
                self._log(cmd.info, task)
            case other:
                self._fail(task, f"command {task.pc}: can't play a {other} command")
        return task.pc + 1

    def _log(self, info: LogLine, task: Task):
        log.write(info.file, info.text if info.var is None else log.shown(task.variables[info.var]))

    def _checked_target(self, task: Task, at: int, target: int) -> int:
        """`target` if it's a command of this macro (or its end), else stops the
        macro. `at` is the jump's own index, for the message."""
        if not 0 <= target <= len(task.cmds):
            self._fail(task, f"command {at}: jump to {target}, but the macro has "
                             f"{len(task.cmds)} commands")
        return target

    def _play_action(self, task: Task, info: ActionCommand):
        match info.input_type:
            case InputType.KEY:
                if info.press_type == PressType.DOWN:
                    self.ct.key_down(info.key)
                    task.held_keys[info.key] = True
                else:
                    self.ct.key_up(info.key)
                    task.held_keys.pop(info.key, None)
            case InputType.MOUSE:
                if info.target is not None:
                    if info.target.found is None:
                        return  # click_text whose button wasn't found: never click blindly
                    at = info.target.found.center  # where it was found, on the screen already
                elif info.var is not None:
                    position = task.variables.get(info.var)
                    try:
                        x, y = (round(n) for n in position)
                    except (TypeError, ValueError):
                        self._fail(task, f"{info.var!r} should be a position, not {position!r}")
                        return
                    at = self.ct.to_screen(x, y)
                else:
                    at = self.ct.to_screen(info.x, info.y)
                if at is None:
                    self._fail(task, "couldn't see Roblox to click in it: is it open and not minimised?")
                    return
                self.ct.move_mouse(*at)
                if info.press_type == PressType.DOWN:
                    self.ct.mouse_down()
                    task.mouse_down_at = at
                else:
                    self.ct.mouse_up()
                    task.mouse_down_at = None

    def _release_held(self, task: Task, forget=True):
        """Lets go of every key and the mouse button the macro is holding down.

        With forget=False (pausing) it remembers them, for _press_held to
        press again on resume. Each release is tried even if one fails (e.g.
        pyautogui's fail-safe), so nothing is left held because of another.
        """
        for key in list(task.held_keys):
            self._try(self.ct.key_up, key)
        if task.mouse_down_at is not None:
            self._try(self.ct.mouse_up)
        if forget:
            task.held_keys.clear()
            task.mouse_down_at = None

    def _press_held(self, task: Task):
        """Presses again what _release_held let go of when pausing."""
        for key in task.held_keys:
            self.ct.key_down(key)
        if task.mouse_down_at is not None:
            self.ct.move_mouse(*task.mouse_down_at)  # the mouse may have moved while paused
            self.ct.mouse_down()

    @staticmethod
    def _try(action, *args):
        try:
            action(*args)
        except Exception as error:
            print(f"couldn't let go: {action.__name__}{args}: {error!r}")

    def _wait(self, info: WaitCommand):
        """Sleeps for info.duration miliseconds"""
        self.task.state = TaskState.SLEEPING
        task = self.task # we save tasks beforehand so that the look up is done before firing
        if now() - task.clock > MAX_CATCH_UP:
            task.clock = now()  # fell far behind: carry on from here
        # Count from where the macro should be, not from now: now() includes how late
        # this wake-up was, and every later wait would inherit it
        task.clock += info.duration / 1000
        task.deadline = task.clock
        self._add_timer(task, task.deadline, lambda: self._make_ready(task))

    def _wait_cond(self, info: WaitUntil):
        """Sleeps until the condition is met"""
        task = self.task # we save tasks beforehand so that the look up is done before firing
        task.state = TaskState.BLOCKED
        task.wait = info
        task.deadline = now() + info.max_duration / 1000
        self._add_timer(task, task.deadline, lambda: self._on_timeout(task))
        self._start_check(task)

    def _jump_check(self, task: Task, info: JumpIfNot):
        """Checks the condition once, on a worker like wait_until's checks."""
        task.state = TaskState.BLOCKED
        task.jump = info
        task.jump_at = task.pc
        task.deadline = None  # no time limit: it waits for its one check
        self._start_check(task)

    def _set_check(self, task: Task, info: SetVar):
        """Works out the value on a worker, trying again while it's NotFound,
        until info.max_duration runs out (like a wait_until's checks)."""
        task.state = TaskState.BLOCKED
        task.setting = info
        task.not_found = None
        task.deadline = now() + info.max_duration / 1000
        self._add_timer(task, task.deadline, lambda: self._on_timeout(task))
        self._start_check(task)

    def _type_variable(self, task: Task, info: TypeVar) -> int:
        """Starts typing what the variable holds: a sub-list of key presses,
        run before the command after this one. Returns where to carry on."""
        wait = lambda ms: {"type": "wait", "duration": ms}
        try:
            cmds = type_commands(str(task.variables[info.name]), wait(info.hold), wait(info.gap))
        except ValueError as error:  # a character with no key
            self._fail(task, f"couldn't type {info.name!r}: {error}")
            return task.pc + 1
        task.stack.append(Frame(task.cmds, task.pc + 1))
        task.cmds = [replace(cmd, joined=True) for cmd in cmds]  # events wait for it all to be typed
        return 0

    # ------------------------------------------------ macro files and events
    #
    # While a macro file plays, its events are checked in turn on the workers.
    # When one is met, the macro is interrupted like a pause: held keys are let
    # go, its wait stops counting, and the event's commands play as a sub-list.
    # Then the macro carries on from where it was, and the event can happen again.

    def _start_macro(self, task: Task, info: MacroBody) -> int:
        task.stack.append(Frame(task.cmds, task.pc + 1, events=info.events))
        task.cmds = info.commands
        self._watch_events(task)
        return 0

    def _leave_macro(self, task: Task) -> int:
        """Plays "stop": drops everything back to the macro file it's in (the
        event's file, in an event). Returns where what ran that file carries on."""
        scope = None
        while task.stack:
            frame = task.stack.pop()
            if scope is None and frame.scope is not None:
                scope = frame.scope
                task.event_rest = now() + EVENT_REST
            elif frame is scope or (scope is None and frame.events is not None):
                task.cmds = frame.cmds
                return frame.pc
        return len(task.cmds)

    def _scopes(self, task: Task) -> list:
        """The frames of the macro files whose events can happen now, outermost
        first. In an event that's the files around its own and those it runs
        itself: not its own, nor what it interrupted."""
        scopes, skip_to = [], None
        for frame in reversed(task.stack):
            if skip_to is not None:
                if frame is skip_to:
                    skip_to = None
            elif frame.scope is not None:
                skip_to = frame.scope
            elif frame.events is not None:
                scopes.append(frame)
        return scopes[::-1]

    def _watch_events(self, task: Task):
        """Checks the next event, if there are any and none is on its way already."""
        if task.watching or task.pending is not None or task.state in (TaskState.DONE, TaskState.PAUSED):
            return
        events = [(scope, event) for scope in self._scopes(task) for event in scope.events]
        # a shared event used by a macro and one it runs happens in the inner one only
        inner = {event.source: i for i, (_, event) in enumerate(events) if event.source}
        events = [(scope, event) for i, (scope, event) in enumerate(events)
                  if event.source is None or inner[event.source] == i]
        if not events:
            return
        if task.event_rest > now():
            self._watch_events_at(task, task.event_rest)
            return

        scope, event = events[task.event_turn % len(events)]
        task.event_turn += 1
        variables = dict(task.variables)
        # cut off last time: this time it finishes
        cuttable, task.cut_off = not task.cut_off, False

        def check():
            with background(cuttable):
                return event.condition.is_met(variables)

        def report(future):  # runs on the worker thread
            if future.cancelled():
                return
            error = future.exception()
            self.inbox.put(EventChecked(task, scope, event, None if error else future.result(), error))

        task.watching = True
        self.pool.submit(check).add_done_callback(report)

    def _watch_events_at(self, task: Task, when):
        def watch():
            task.watching = False
            self._watch_events(task)

        task.watching = True
        self._push_timer(task, when, watch)

    def _on_event_checked(self, task, scope, event, result, error):
        task.watching = False
        if task.state in (TaskState.DONE, TaskState.PAUSED):
            return  # resuming checks again
        if isinstance(error, CutOff):  # the same event again next
            task.cut_off = True
            task.event_turn -= 1
            self._watch_events_at(task, now() + POLL_INTERVAL)
        # a variable with no value yet just means not met: the macro may be about to set it
        elif error is not None and not isinstance(error, NotSet) and scope in self._scopes(task):
            self._fail(task, f"couldn't check for the event {event.condition}: {error!r}")
        elif result:
            task.pending = (scope, event)
            if not task.current.joined:  # else _run_task starts it once the press is over
                self._start_event(task)
        else:
            self._watch_events_at(task, now() + POLL_INTERVAL)

    def _start_event(self, task: Task):
        """Interrupts the macro to play the pending event."""
        (scope, event), task.pending = task.pending, None
        if scope not in self._scopes(task):  # its macro ended in the meantime
            self._watch_events(task)
            return

        waiting = task.state in (TaskState.SLEEPING, TaskState.BLOCKED)
        self._cancel_timers(task)
        self._release_held(task, forget=False)
        task.stack.append(Frame(task.cmds, task.pc, scope=scope,
                                state=task.state if waiting else None, remaining=self._time_left(task),
                                saved={name: getattr(task, name) for name in INTERRUPTED}))
        for name, value in INTERRUPTED.items():
            setattr(task, name, dict(value) if isinstance(value, dict) else value)
        task.check_id += 1  # the answer to a check it interrupted is ignored
        task.checking = False
        task.cmds, task.pc = event.commands, 0
        task.clock = now()
        self._watch_events(task)  # those of the macros around this one
        if waiting:
            self._make_ready(task)

    def _end_frame(self, task: Task):
        """The current list ended: goes back to what it was played from."""
        frame = task.stack.pop()
        task.cmds, task.pc = frame.cmds, frame.pc
        if frame.scope is None:
            return
        # an event ended: carry on with what it interrupted
        self._release_held(task)
        for name, value in frame.saved.items():
            setattr(task, name, value)
        self._press_held(task)
        task.event_rest = now() + EVENT_REST
        if frame.state is None:
            task.clock = now()
        else:
            self._carry_on_waiting(task, frame.state, frame.remaining)
        self._watch_events(task)

    def _check(self, task: Task):
        """What the worker runs: a set's reporter, or a condition's is_met."""
        variables = dict(task.variables)
        if task.setting is not None:
            reporter = task.setting.reporter
            return lambda: reporter.report(variables)
        condition = task.jump.condition if task.jump is not None else task.wait.condition
        return lambda: condition.is_met(variables)

    def _start_check(self, task):
        """Queues up response listener on condition checks"""
        task.check_id += 1
        check_id = task.check_id

        def report(future):  # runs on the worker thread
            if future.cancelled():
                return
            error = future.exception()
            result = None if error else future.result()
            self.inbox.put(CheckDone(task, check_id, result, error))

        task.checking = True
        self.pool.submit(self._check(task)).add_done_callback(report)

    def _on_check_done(self, task, result, error):
        task.checking = False
        if task.state != TaskState.BLOCKED:
            # late checks
            return

        if task.jump is not None:
            self._on_jump_check_done(task, result, error)
            return
        if task.setting is not None:
            self._on_set_done(task, result, error)
            return

        if error is not None:
            if task.wait.stop_if_unmet:
                self._fail(task, f"couldn't check for {task.wait.condition}: {error!r}")
                return
            # TODO: print out the error, for now continue on like usual
            self._finish_wait_until(task, False)
            return

        if result == False:
            self._add_timer(task, now() + POLL_INTERVAL, lambda: self._start_check(task))
            return

        self._finish_wait_until(task, True)

    def _on_jump_check_done(self, task, result, error):
        info, task.jump = task.jump, None
        if error is not None:
            self._fail(task, f"couldn't check for {info.condition}: {error!r}")
            return
        if not result:
            task.pc = self._checked_target(task, task.jump_at, task.jump_at + info.offset)
            if task.state == TaskState.DONE:  # bad target: _fail stopped it
                return
        task.clock = now()  # the check took an unpredictable time: later waits count from here
        self._make_ready(task)

    def _on_set_done(self, task, value, error):
        if isinstance(error, NotFound):  # not on screen yet: try again
            task.not_found = str(error)
            self._add_timer(task, now() + POLL_INTERVAL, lambda: self._start_check(task))
            return
        info, task.setting = task.setting, None
        if error is not None:
            self._fail(task, f"couldn't work out {info.name!r}: {error}")
            return
        task.variables[info.name] = value
        self._cancel_timers(task)  # its timeout
        task.clock = now()  # reading took an unpredictable time: later waits count from here
        self._make_ready(task)

    def _on_timeout(self, task):
        if task.state != TaskState.BLOCKED:
            return

        if task.setting is not None:
            seconds = task.setting.max_duration / 1000
            self._fail(task, f"gave up after {seconds:g} s working out {task.setting.name!r}: "
                             f"{task.not_found or 'the screen was still being read'}")
            return
        if task.wait.stop_if_unmet:
            seconds = task.wait.max_duration / 1000
            self._fail(task, f"gave up after {seconds:g} s waiting for {task.wait.condition}")
            return
        # TODO: print out error
        self._finish_wait_until(task, False)

    def _finish_wait_until(self, task, result):
        task.result = result
        self._cancel_timers(task)
        task.clock = now()  # it ended at an unpredictable time: later waits count from here
        self._make_ready(task)

    def _pause(self):
        task = self.task
        if task is None or task.state not in (TaskState.SLEEPING, TaskState.BLOCKED):
            return

        task.remaining = self._time_left(task)
        self._cancel_timers(task)  # so the wait can't end while paused
        task.paused_from = task.state
        task.state = TaskState.PAUSED
        # Let go while paused, or they stay held in the game (a character keeps
        # walking); remember them to press again on resume
        self._release_held(task, forget=False)

    def _resume(self):
        task = self.task
        if task is None or task.state != TaskState.PAUSED:
            return

        self._press_held(task)
        self._carry_on_waiting(task, task.paused_from, task.remaining)
        self._watch_events(task)

    @staticmethod
    def _time_left(task):
        """Seconds left on its wait. None for a jump_if_not's check, which has no deadline."""
        return None if task.deadline is None else max(task.deadline - now(), 0)

    def _carry_on_waiting(self, task, state, remaining):
        """Goes back to a wait that was paused or interrupted with `remaining` seconds left."""
        if task.jump is not None:
            # Its answer, if it came while paused, was dropped (the screen may
            # have changed since): wait for the running check, or check again
            task.state = TaskState.BLOCKED
            if not task.checking:
                self._start_check(task)
            return

        task.deadline = now() + remaining
        if state == TaskState.SLEEPING:
            task.clock = task.deadline  # the pause shifted the whole macro later
            task.state = TaskState.SLEEPING
            self._add_timer(task, task.deadline, lambda: self._make_ready(task))
        else:
            task.state = TaskState.BLOCKED
            self._add_timer(task, task.deadline, lambda: self._on_timeout(task))
            # A check still running from before the pause will report back now
            # that the task is BLOCKED again; starting another would mean two
            # checks in a row on every failure
            if not task.checking:
                self._start_check(task)

    def _fail(self, task, reason):
        task.error = reason
        task.result = False
        self._stop()

    def _stop(self):
        task = self.task
        if task is None:
            return

        self._cancel_timers(task)
        if task.state != TaskState.PAUSED:
            self._release_held(task)
        else:
            # already let go when it paused: just forget them
            task.held_keys.clear()
            task.mouse_down_at = None
        task.state = TaskState.DONE
        self.task = None
