from __future__ import annotations

import math
import random
from typing import Protocol

from finance.services.networth import format_cents


class HasAmount(Protocol):
    id: int
    amount_cents: int


def mask_amount_display(formatted: str) -> str:
    return "".join("X" if char.isdigit() else char for char in formatted)


def display_cents(cents: int, *, demo_mode: bool = False) -> str:
    formatted = format_cents(cents)
    if demo_mode:
        return mask_amount_display(formatted)
    return formatted


def sample_transactions(transactions: list[HasAmount], ratio: float = 0.25) -> list[HasAmount]:
    if not transactions:
        return []
    if ratio >= 1.0:
        return list(transactions)

    positives = [txn for txn in transactions if txn.amount_cents > 0]
    negatives = [txn for txn in transactions if txn.amount_cents < 0]
    neutral = [txn for txn in transactions if txn.amount_cents == 0]

    selected: list[HasAmount] = []
    seen_ids: set[int] = set()

    def add_items(items: list[HasAmount]) -> None:
        for item in items:
            if item.id in seen_ids:
                continue
            selected.append(item)
            seen_ids.add(item.id)

    for group in (positives, negatives, neutral):
        if not group:
            continue
        count = max(1, math.ceil(len(group) * ratio))
        picks = random.sample(group, min(count, len(group)))
        add_items(picks)

    target = max(len(selected), math.ceil(len(transactions) * ratio))
    remainder = [txn for txn in transactions if txn.id not in seen_ids]
    if len(selected) < target and remainder:
        random.shuffle(remainder)
        add_items(remainder[: target - len(selected)])

    return selected