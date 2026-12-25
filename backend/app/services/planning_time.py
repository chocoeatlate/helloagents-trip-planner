"""单次生成或重排的时限。asyncio.to_thread 会复制当前请求的上下文。"""

from concurrent.futures import CancelledError
from contextvars import ContextVar
from threading import Event
from time import monotonic


planning_window: ContextVar[tuple[float, Event] | None] = ContextVar("planning_window", default=None)
response_target: ContextVar[float | None] = ContextVar("response_target", default=None)


def interactive_plan() -> bool:
    return response_target.get() is not None


def target_seconds() -> float:
    """首份可行行程的软目标，不能用它把仍在计算的请求截断。"""
    target = response_target.get()
    return float("inf") if target is None else max(0.0, target - monotonic())


def remaining_seconds() -> float:
    window = planning_window.get()
    if window is None:
        return float("inf")
    deadline, stopped = window
    if stopped.is_set():
        raise CancelledError()
    return max(0.0, deadline - monotonic())
