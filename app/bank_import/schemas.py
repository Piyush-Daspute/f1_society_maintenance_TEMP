"""Validated API payloads for bank-import review."""
from typing import Literal

from pydantic import BaseModel, Field


class SenderMappingIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=160)
    flat_id: int = Field(gt=0)
    active: bool = True


class TransactionAssignmentIn(BaseModel):
    flat_id: int | None
    payment_category: Literal["maintenance", "other"]
    other_comment: str = Field(default="", max_length=500)


class PaymentApprovalIn(BaseModel):
    flat_id: int = Field(gt=0)
    payment_category: Literal["maintenance", "other"]
    other_comment: str = Field(default="", max_length=500)
    confirm_possible_duplicate: bool = False


class TransactionCorrectionIn(BaseModel):
    post_date: str | None = Field(default=None, max_length=10)
    value_date: str | None = Field(default=None, max_length=10)
    transaction_id: str | None = Field(default=None, max_length=80)
    remitter_name: str | None = Field(default=None, max_length=160)
    transaction_type: Literal["NEFT", "IMPS", "UPI", "INB MBS", "Cheque deposit", "Other"] | None = None
    bank_identifier: str | None = Field(default=None, max_length=40)
    remitter_identifier: str | None = Field(default=None, max_length=80)
    upi_identifier: str | None = Field(default=None, max_length=128)
    possible_flat_number: str | None = Field(default=None, max_length=12)
    payment_purpose: str | None = Field(default=None, max_length=160)
    credit_amount_minor: int | None = Field(default=None, ge=0)
    debit_amount_minor: int | None = Field(default=None, ge=0)


class ReceiptRetryIn(BaseModel):
    confirm_uncertain: bool = False


class HistoricalImportIn(BaseModel):
    confirm: bool
    preview_count: int = Field(ge=0)
