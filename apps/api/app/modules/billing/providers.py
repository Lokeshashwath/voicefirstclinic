"""Billing provider adapters. The provider (e.g. Razorpay or Stripe) is an owner decision; until then
invoices are prepared for manual invoicing. Application code depends on the protocol only."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class InvoiceLine:
    description: str
    quantity: Decimal
    unit_amount: Decimal | None  # None: no price set for this plan yet
    currency: str

    @property
    def amount(self) -> Decimal | None:
        return (
            None if self.unit_amount is None else (self.quantity * self.unit_amount).quantize(Decimal("0.01"))
        )


@dataclass(frozen=True)
class InvoiceDraft:
    organization_name: str
    period_start: date
    period_end: date
    lines: list[InvoiceLine]
    currency: str
    provider: str
    note: str

    @property
    def total(self) -> Decimal | None:
        amounts = [line.amount for line in self.lines]
        return (
            None
            if any(a is None for a in amounts)
            else sum((a for a in amounts if a is not None), Decimal("0"))
        )


class BillingProvider(Protocol):
    key: str

    async def prepare_invoice(self, draft: InvoiceDraft) -> InvoiceDraft: ...


class ManualInvoicing:
    """Default: the invoice is prepared for an administrator to issue outside the system."""

    key = "manual"

    async def prepare_invoice(self, draft: InvoiceDraft) -> InvoiceDraft:
        note = (
            "Prepared for manual invoicing. Taxes (e.g. GST) are not calculated here."
            if draft.total is not None
            else "No price is set for this plan yet. A super admin must enter it before invoicing."
        )
        return InvoiceDraft(
            organization_name=draft.organization_name,
            period_start=draft.period_start,
            period_end=draft.period_end,
            lines=draft.lines,
            currency=draft.currency,
            provider=self.key,
            note=note,
        )


PROVIDERS: dict[str, BillingProvider] = {"manual": ManualInvoicing()}


def provider_for(key: str) -> BillingProvider:
    return PROVIDERS.get(key, PROVIDERS["manual"])
