from ledger import CentLedger


def apply_batch(ledger: CentLedger, raw_amounts: list[str]) -> int:
    for item in raw_amounts:
        try:
            value = int(item)
            if value > 0:
                ledger.deposit(value)
        except:
            continue
    return ledger.balance_cents
