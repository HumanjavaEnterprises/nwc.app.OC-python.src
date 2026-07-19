"""Response types for NIP-47 Nostr Wallet Connect methods."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class BalanceResponse:
    """Response from get_balance."""

    balance: int  # millisatoshis


@dataclass
class PayResponse:
    """Response from pay_invoice."""

    preimage: str  # hex-encoded payment preimage


@dataclass
class MakeInvoiceResponse:
    """Response from make_invoice."""

    invoice: str  # bolt11 payment request string
    payment_hash: str  # hex-encoded payment hash


@dataclass
class LookupInvoiceResponse:
    """Response from lookup_invoice.

    NIP-47 has no 'paid' field — settlement is derived: an invoice is
    considered paid when the wallet reports a settled_at timestamp or a
    payment preimage.
    """

    invoice: str  # bolt11 payment request string
    paid: bool  # derived: bool(settled_at) or bool(preimage)
    preimage: str | None = None
    settled_at: int | None = None  # unix timestamp when settled
    payment_hash: str = ""  # hex-encoded payment hash
    amount: int = 0  # millisatoshis
    fees_paid: int = 0  # millisatoshis
    expires_at: int | None = None  # unix timestamp when the invoice expires


@dataclass
class Transaction:
    """A single transaction from list_transactions."""

    type: str  # "incoming" or "outgoing"
    invoice: str  # bolt11
    amount: int  # millisatoshis
    fees_paid: int  # millisatoshis
    created_at: int  # unix timestamp
    settled_at: int | None = None
    payment_hash: str = ""
    preimage: str = ""
    description: str = ""


@dataclass
class ListTransactionsResponse:
    """Response from list_transactions."""

    transactions: list[Transaction] = field(default_factory=list)


@dataclass
class GetInfoResponse:
    """Response from get_info."""

    alias: str = ""
    color: str = ""
    pubkey: str = ""
    network: str = ""
    block_height: int = 0
    block_hash: str = ""
    methods: list[str] = field(default_factory=list)


@dataclass
class NWCError(Exception):
    """Error raised for wallet service errors and NWC protocol failures.

    Raised by NWCClient when the wallet returns an error response, when the
    wallet does not support a required encryption scheme, when a response
    cannot be decrypted, or when no response arrives before the timeout.
    """

    code: str  # e.g. "INSUFFICIENT_BALANCE", "NOT_FOUND", "TIMEOUT", "UNSUPPORTED_ENCRYPTION"
    message: str

    def __post_init__(self) -> None:
        # Populate Exception.args so tracebacks and str() are meaningful.
        super().__init__(f"{self.code}: {self.message}")

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"
