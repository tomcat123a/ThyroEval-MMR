"""共享限流器（整个并行进程内唯一并发来源）。

设计要点（对应并发与限流规则）：
- 并发唯一化：并发上限只由 `current_concurrency()` 常量决定，线程池与信号量共用该值。
- 网络层禁止自动重试：由调用方把 HTTPAdapter.max_retries 设为 0。
- 429 显式退避：优先回退 Retry-After，否则 2^n 指数退避，钳制到 [1, 60] 秒。
- 全局冷却：任一请求被限流时，统一 pause 同进程所有线程，冷却期不发新请求。
- 自适应降并发：每次限流下调一档有效并发；连续成功若干次后缓慢回收一档。
- 重试计入并发名额：每次尝试都重新 acquire 一个名额，次数有上限（默认 4）。
- 可观测：可读取冷却次数、当前有效并发达成进度日志。

本模块只做“名额 + 冷却 + 自适应”，不做网络请求。
"""

from __future__ import annotations

import contextlib
import threading
import time
from typing import Iterator

# 单一并发常量：全流水线并发上限都从这里取。
MAX_CONCURRENCY = 10
MIN_CONCURRENCY = 1
MAX_ATTEMPTS = 4
COOLDOWN_MIN = 1.0
COOLDOWN_MAX = 60.0
RECOVER_EVERY = 1  # 每次成功回收一档，不超过原始上限


def current_concurrency() -> int:
    """全流水线并发上限的唯一来源。"""
    return MAX_CONCURRENCY


class SharedLimiter:
    """线程安全的共享限流器：名额控制 + 全局冷却 + 自适应降并发。"""

    def __init__(self, concurrency: int | None = None, max_attempts: int = MAX_ATTEMPTS) -> None:
        self.ceiling = max(MIN_CONCURRENCY, int(concurrency or current_concurrency()))
        self.effective = self.ceiling
        self.max_attempts = int(max_attempts)
        self._active = 0
        self._paused_until = 0.0
        self._success_streak = 0
        self._cooldowns = 0
        self._cond = threading.Condition()

    @contextlib.contextmanager
    def slot(self) -> Iterator[None]:
        self.acquire()
        try:
            yield
        finally:
            self.release()

    def acquire(self) -> None:
        with self._cond:
            while True:
                now = time.monotonic()
                if now < self._paused_until:
                    # 全局冷却：所有线程一起等待。
                    self._cond.wait(min(self._paused_until - now, 1.0))
                    continue
                if self._active < self.effective:
                    self._active += 1
                    return
                self._cond.wait(0.5)

    def release(self) -> None:
        with self._cond:
            self._active = max(0, self._active - 1)
            self._cond.notify_all()

    def cooldown(self, attempt: int, retry_after: float | None = None) -> float:
        """记录一次限流：设置全局冷却并下调一档并发，返回冷却秒数。"""
        with self._cond:
            if isinstance(retry_after, (int, float)) and retry_after > 0:
                wait = float(retry_after)
            else:
                wait = float(2 ** int(attempt))
            wait = min(max(wait, COOLDOWN_MIN), COOLDOWN_MAX)
            self._paused_until = max(self._paused_until, time.monotonic() + wait)
            if self.effective > MIN_CONCURRENCY:
                self.effective -= 1
            self._success_streak = 0
            self._cooldowns += 1
            self._cond.notify_all()
            return wait

    def succeed(self) -> None:
        """记录一次成功：连续成功 RECOVER_EVERY 次后回收一档并发。"""
        with self._cond:
            self._success_streak += 1
            if self._success_streak >= RECOVER_EVERY and self.effective < self.ceiling:
                self.effective += 1
                self._success_streak = 0
                self._cond.notify_all()

    @property
    def cooldown_count(self) -> int:
        with self._cond:
            return self._cooldowns

    def snapshot(self) -> str:
        with self._cond:
            return (
                f"effective={self.effective}/{self.ceiling} "
                f"active={self._active} cooldowns={self._cooldowns}"
            )


# 进程级默认限流器：所有并行调用共用一个实例即可获得全局冷却效果。
DEFAULT_LIMITER = SharedLimiter()
