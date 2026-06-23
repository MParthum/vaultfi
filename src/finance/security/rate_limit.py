from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class UnlockRateLimiter:
    max_attempts: int = 5
    base_delay_seconds: float = 2.0
    max_delay_seconds: float = 300.0
    failed_attempts: int = 0
    locked_until: float = field(default=0.0)

    def seconds_remaining(self) -> float:
        remaining = self.locked_until - time.time()
        return max(0.0, remaining)

    def is_locked(self) -> bool:
        return self.seconds_remaining() > 0

    def record_failure(self) -> None:
        self.failed_attempts += 1
        if self.failed_attempts >= self.max_attempts:
            exponent = self.failed_attempts - self.max_attempts + 1
            delay = min(self.base_delay_seconds * (2**exponent), self.max_delay_seconds)
            self.locked_until = time.time() + delay

    def record_success(self) -> None:
        self.failed_attempts = 0
        self.locked_until = 0.0