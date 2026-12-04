"""Provider-neutral attempt plans and explicit budget preflight."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Attempt:
    """One attempt at a scheduled run, with a hard cost ceiling in micros."""

    run_id: str
    number: int
    max_cost_micros: int

    def __post_init__(self):
        if not isinstance(self.run_id, str) or not self.run_id:
            raise ValueError("run ID is required")
        if type(self.number) is not int or self.number < 1:
            raise ValueError("attempt number must be a positive integer")
        if type(self.max_cost_micros) is not int or self.max_cost_micros < 0:
            raise ValueError("attempt cost ceiling must be a nonnegative integer")


@dataclass(frozen=True)
class Budget:
    """Maximum attempts and total cost for a single experiment."""

    max_attempts: int
    max_cost_micros: int

    def __post_init__(self):
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise ValueError("attempt ceiling must be a positive integer")
        if type(self.max_cost_micros) is not int or self.max_cost_micros < 0:
            raise ValueError("budget cost ceiling must be a nonnegative integer")


def preflight(attempts: tuple[Attempt, ...], *, budget: Budget) -> int:
    """Validate an immutable plan and return its maximum reserved cost.

    This check is pure. The eventual executor must obtain authorization,
    enforce each ceiling before dispatch, and account for every attempt.
    """
    if not isinstance(budget, Budget):
        raise ValueError("explicit budget required")
    if type(attempts) is not tuple or not 0 < len(attempts) <= budget.max_attempts:
        raise ValueError("invalid plan or attempt ceiling exceeded")

    next_number = {}
    reserved = 0
    for attempt in attempts:
        if not isinstance(attempt, Attempt):
            raise ValueError("invalid planned attempt")
        expected = next_number.get(attempt.run_id, 1)
        if attempt.number != expected:
            raise ValueError("attempt numbers must be consecutive per run")
        next_number[attempt.run_id] = expected + 1
        reserved += attempt.max_cost_micros
        if reserved > budget.max_cost_micros:
            raise ValueError("planned cost exceeds budget")
    return reserved
