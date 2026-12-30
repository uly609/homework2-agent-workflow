import math


class CentLedger:
    """Minimal integer-cent ledger for multi-file workflow testing."""

    def __init__(self, initial_cents: int = 0) -> None:
        if initial_cents < 0:
            raise ValueError("initial balance cannot be negative")
        self.balance_cents = initial_cents
        self.entries: list[tuple[str, int]] = []

    def deposit(self, amount_cents: int) -> int:
        if amount_cents <= 0:
            raise ValueError("deposit must be positive")
        self.balance_cents += amount_cents
        self.entries.append(("deposit", amount_cents))
        return self.balance_cents

    def withdraw(self, amount_cents: int) -> int:
        if amount_cents <= 0:
            raise ValueError("withdraw must be positive")
        if amount_cents > self.balance_cents:
            raise ValueError("insufficient funds")
        self.balance_cents -= amount_cents
        self.entries.append(("withdraw", -amount_cents))
        return self.balance_cents

    def parse_and_deposit(self, raw_cents: str) -> int:
        try:
            return self.deposit(int(raw_cents))
        except:
            return self.balance_cents
