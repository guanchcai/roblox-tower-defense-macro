import heapq
import itertools
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Callable

from macroapp.input.controller import Controller
from macroapp.macro.command import (ActionCommand, Command, CommandType, InputType, JumpIfNot,
                                    PressType, SetVar, TypeVar, WaitCommand, WaitUntil,
                                    type_commands)
from macroapp.macro.reporter import NotFound

POLL_INTERVAL = 0.1  # seconds between checks of a wait-until condition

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
    # (cmds, pc) to go back to when the current list ends: "type" with a
    # reporter types its text as a list of key presses run in between
    stack: list = field(default_factory=list)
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
    mouse_down_at: tuple | None = None              # where the mouse button went down, if it's down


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
        self.timers = []              # heap of Timer; with one macro it holds at most two live
                                      # timers: a wait-until's timeout and its next re-check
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
        """Adds a timer to the timer list"""
        timer = Timer(when, next(self._seq), task, action)
        heapq.heappush(self.timers, timer)
        task.timers.append(timer)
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
                    task.cmds, task.pc = task.stack.pop()
                    continue
                self._release_held(task)  # a macro that ends holding a key down: let go
                task.state = TaskState.DONE
                break

            here = task.pc
            # Set straight away, even if the command just put the task to sleep:
            # it wakes up at task.pc, so a wait that didn't move it on would run again
            task.pc = self._play_command(task, task.cmds[here])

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
            case other:
                self._fail(task, f"command {task.pc}: can't play a {other} command")
        return task.pc + 1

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
        task.stack.append((task.cmds, task.pc + 1))
        task.cmds = cmds
        return 0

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

        # a jump_if_not's check has no deadline: it has nothing to save
        task.remaining = None if task.deadline is None else max(task.deadline - now(), 0)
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
        if task.jump is not None:
            # Its answer, if it came while paused, was dropped (the screen may
            # have changed since): wait for the running check, or check again
            task.state = TaskState.BLOCKED
            if not task.checking:
                self._start_check(task)
            return

        task.deadline = now() + task.remaining
        if task.paused_from == TaskState.SLEEPING:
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
