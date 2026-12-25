"""A read-only sandwich estimate for tomorrow. Run with .venv/bin/python sandwiches.py."""

from datetime import time

from supplypilot.examples.sandwiches import ALLEN, DALLAS, PLANO, dallas_example


if __name__ == "__main__":
    pending = dallas_example()
    needs = pending.position
    print(
        f"Dallas needs {needs.gap} more sandwiches. Plano can spare {PLANO.surplus}. "
        f"Allen keeps all {ALLEN.on_hand}."
    )
    print(
        f"That leaves {needs.to_buy} to buy. A offers {pending.from_a}. "
        f"Until B confirms a fee and delivery by 8 a.m., {pending.uncovered} remain uncovered."
    )

    priced = dallas_example(b_arrival=time(7, 45), b_fee_cents=800)
    print(
        f"If B confirms {priced.from_b} at 7:45 a.m. with $8 delivery, "
        f"the plan costs ${priced.spend_cents / 100:.2f}. "
        f"That leaves ${priced.remaining_budget_cents / 100:.2f} of the $240 budget."
    )
    expected = DALLAS.on_hand + needs.transferable + priced.from_a + priced.from_b
    print(f"Dallas has {DALLAS.on_hand} on hand now and would have {expected} after all receipts.")
