"""Simulated payment provider. No network, no card data, fully deterministic.

Kept behind a tiny interface (`charge`) so a real gateway could replace it later
without touching order logic. It never decides order or inventory state.
"""

import secrets
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal


@dataclass(frozen=True)
class ChargeResult:
    succeeded: bool
    reference: str


class MockPaymentProvider:
    def charge(
        self,
        *,
        amount: Decimal,
        currency: str,
        simulate: Literal["SUCCESS", "FAILURE"],
    ) -> ChargeResult:
        return ChargeResult(
            succeeded=simulate == "SUCCESS", reference=f"mock_{secrets.token_hex(12)}"
        )


provider = MockPaymentProvider()
