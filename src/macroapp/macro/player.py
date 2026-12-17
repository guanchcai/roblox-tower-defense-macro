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
from macroapp.macro.command import (ActionCommand, Command, CommandType, InputType, PressType,
                                    WaitCommand, WaitUntil)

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
    deadline: float | None = None
    clock: float = 0.0                      # when the macro should be now; waits count from here
    result: bool | None = None
    timers: list = field(default_factory=list)
    remaining: float | None = None          # seconds left on its wait, saved while PAUSED
    paused_from: TaskState | None = None    # SLEEPING or BLOCKED, to go back to on resume
    checking: bool = False                  # a condition check is running on a worker
    error: str | None = None                # why the macro stopped early, if it did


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
            while len(self.timers) > 0 and (self.timers[0].time <= now() or self.timers[0].cancelled):
                timer = heapq.heappop(self.timers)
                if not timer.cancelled:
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
            case CheckDone(task, result, error):
                self._on_check_done(task, result, error)
            case Pause():
                self._pause()
            case Resume():
                self._resume()
            case Stop():
                self._stop()
            case Shutdown():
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
                task.state = TaskState.DONE
                break

            cmd = task.cmds[task.pc]
            self._play_command(cmd)

            task.pc += 1

    def _play_command(self, cmd: Command):
        match cmd.type:
            case CommandType.ACTION:
                self._play_action(cmd.info)
            case CommandType.WAIT:
                self._wait(cmd.info)
            case CommandType.WAIT_UNTIL:
                self._wait_cond(cmd.info)
            case _:
                pass

    def _play_action(self, info: ActionCommand):
        match info.input_type:
            case InputType.KEY:
                if info.press_type == PressType.DOWN:
                    self.ct.key_down(info.key)
                else:
                    self.ct.key_up(info.key)
            case InputType.MOUSE:
                if info.target is None:
                    x, y = info.x, info.y
                elif info.target.found is not None:
                    x, y = info.target.found.center  # click_text: where it was found
                else:
                    return  # click_text whose button wasn't found: never click blindly
                self.ct.move_mouse(x, y)
                if info.press_type == PressType.DOWN:
                    self.ct.mouse_down()
                else:
                    self.ct.mouse_up()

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

    def _start_check(self, task):
        """Queues up response listener on condition checks"""
        def report(future):  # runs on the worker thread
            if future.cancelled():
                return
            error = future.exception()
            result = None if error else future.result()
            self.inbox.put(CheckDone(task, result, error))

        task.checking = True
        self.pool.submit(task.wait.condition.is_met).add_done_callback(report)

    def _on_check_done(self, task, result, error):
        task.checking = False
        if task.state != TaskState.BLOCKED:
            # late checks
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

    def _on_timeout(self, task):
        if task.state != TaskState.BLOCKED:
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

        task.remaining = max(task.deadline - now(), 0)
        self._cancel_timers(task)  # so the wait can't end while paused
        task.paused_from = task.state
        task.state = TaskState.PAUSED
        # TODO: release any keys / mouse buttons the task is holding down, or they
        # stay held in the game while paused. Track them in _play_action
        # (e.g. a set on the Task) so _pause knows what to release.

    def _resume(self):
        task = self.task
        if task is None or task.state != TaskState.PAUSED:
            return

        # TODO: press down again the keys / mouse buttons released in _pause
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
        task.state = TaskState.DONE
        self.task = None
        # TODO: release any keys / mouse buttons the task is holding down
