"""NWC client — connect to a wallet service and send NIP-47 requests."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

import websockets

from nostrkey.events import UnsignedEvent, sign_event, NostrEvent, verify_event
from nostrkey.crypto import encrypt, decrypt
from nostrkey.keys import private_key_to_public_key

from nostrwalletconnect.connection import NWCConnection
from nostrwalletconnect.types import (
    BalanceResponse,
    GetInfoResponse,
    ListTransactionsResponse,
    LookupInvoiceResponse,
    MakeInvoiceResponse,
    NWCError,
    PayResponse,
    Transaction,
)

# NIP-47 event kinds
NWC_REQUEST_KIND = 23194
NWC_RESPONSE_KIND = 23195
NWC_INFO_KIND = 13194

# Default timeout for waiting on wallet responses (seconds)
DEFAULT_TIMEOUT = 30


class NWCClient:
    """Async client for Nostr Wallet Connect (NIP-47).

    Connects to a wallet service via a relay and sends encrypted payment
    requests. Communication uses NIP-44 (nip44_v2) encryption over NIP-47
    event kinds. Per NIP-47, NIP-44 may only be used when the wallet's
    kind-13194 info event advertises it, so on connect the client fetches
    that event and refuses NIP-04-only wallets (nostrkey has no NIP-04
    implementation — NIP-04 fallback is a follow-up).

    Usage:
        from nostrwalletconnect import NWCClient

        async with NWCClient("nostr+walletconnect://...") as nwc:
            balance = await nwc.get_balance()
            print(f"Balance: {balance.balance} msats")
    """

    def __init__(self, connection_string: str, timeout: int = DEFAULT_TIMEOUT):
        """Initialize the NWC client.

        Args:
            connection_string: A nostr+walletconnect:// URI from the wallet service.
            timeout: Seconds to wait for wallet responses (default 30).
        """
        self._conn = NWCConnection.parse(connection_string)
        self._timeout = timeout
        self._ws = None
        self._negotiated_encryption: str | None = None
        try:
            self._client_pubkey = private_key_to_public_key(self._conn.secret)
        except Exception:
            raise ValueError("Invalid secret key in NWC connection string")

    async def __aenter__(self):
        # TLS certificate verification: websockets.connect() uses the default
        # ssl context when the URI scheme is wss://, which validates certificates
        # against the system trust store. No explicit ssl= parameter is needed.
        self._ws = await websockets.connect(self._conn.relay)
        try:
            await self._negotiate_encryption()
        except BaseException:
            await self._ws.close()
            self._ws = None
            raise
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._ws:
            await self._ws.close()

    async def _negotiate_encryption(self) -> None:
        """Fetch the wallet's kind-13194 info event and negotiate encryption.

        Per NIP-47, requests default to NIP-04; NIP-44 may only be used when
        the wallet's info event advertises it via an ['encryption', ...] tag.
        This client only implements NIP-44 (nip44_v2, via nostrkey), so it
        raises NWCError for wallets that do not advertise nip44_v2.

        Raises:
            NWCError: If the info event is missing, does not advertise
                nip44_v2, or the relay does not answer within the timeout.
        """
        sub_id = f"nwcinfo-{uuid.uuid4().hex[:8]}"
        sub_filter = {
            "kinds": [NWC_INFO_KIND],
            "authors": [self._conn.wallet_pubkey],
            "limit": 1,
        }
        await self._ws.send(json.dumps(["REQ", sub_id, sub_filter]))

        schemes: list[str] | None = None
        deadline = time.monotonic() + self._timeout
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise asyncio.TimeoutError
                try:
                    raw = await asyncio.wait_for(self._ws.recv(), timeout=remaining)
                except asyncio.TimeoutError:
                    raise NWCError(
                        code="TIMEOUT",
                        message=(
                            f"No wallet info event (kind {NWC_INFO_KIND}) from relay "
                            f"within {self._timeout}s"
                        ),
                    ) from None

                try:
                    data = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    continue
                if not isinstance(data, list) or len(data) < 2 or data[1] != sub_id:
                    continue

                if data[0] == "EOSE":
                    break  # no (valid) stored info event on this relay

                if data[0] == "EVENT" and len(data) >= 3 and isinstance(data[2], dict):
                    info = self._validated_event(data[2], expected_kind=NWC_INFO_KIND)
                    if info is None:
                        continue  # forged/malformed info event — ignore
                    schemes = []
                    for tag in info.tags:
                        if len(tag) >= 2 and tag[0] == "encryption":
                            # Space-separated list of supported schemes
                            schemes.extend(tag[1].split())
                    break
        finally:
            await self._ws.send(json.dumps(["CLOSE", sub_id]))

        if schemes is None:
            raise NWCError(
                code="UNSUPPORTED_ENCRYPTION",
                message=(
                    "Wallet info event (kind 13194) not found on relay — cannot "
                    "confirm NIP-44 support. Per NIP-47 the default is NIP-04, "
                    "which this client does not implement (nostrkey has no NIP-04 "
                    "support yet — NIP-04 fallback is a planned follow-up)."
                ),
            )
        if "nip44_v2" not in schemes:
            raise NWCError(
                code="UNSUPPORTED_ENCRYPTION",
                message=(
                    "Wallet only supports NIP-04 encryption (info event does not "
                    "advertise nip44_v2). This client requires nip44_v2 — nostrkey "
                    "has no NIP-04 implementation yet (planned follow-up)."
                ),
            )
        self._negotiated_encryption = "nip44_v2"

    def _validated_event(
        self,
        raw_event: dict,
        expected_kind: int,
        request_id: str | None = None,
    ) -> NostrEvent | None:
        """Validate a raw event dict received from the relay.

        Checks structure, kind, that the author is the wallet pubkey, an
        ['e', request_id] tag when request_id is given, and the BIP-340
        signature over the recomputed event id.

        Returns:
            The parsed NostrEvent, or None if any check fails.
        """
        try:
            event = NostrEvent(
                id=raw_event["id"],
                pubkey=raw_event["pubkey"],
                created_at=raw_event["created_at"],
                kind=raw_event["kind"],
                tags=raw_event["tags"],
                content=raw_event["content"],
                sig=raw_event["sig"],
            )
        except (KeyError, TypeError):
            return None
        if event.kind != expected_kind:
            return None
        if event.pubkey != self._conn.wallet_pubkey:
            return None
        if request_id is not None and not any(
            len(tag) >= 2 and tag[0] == "e" and tag[1] == request_id for tag in event.tags
        ):
            return None
        try:
            if not verify_event(event):
                return None
        except Exception:
            return None
        return event

    async def _send_request(self, method: str, params: dict[str, Any] | None = None) -> dict:
        """Send an encrypted NIP-47 request and wait for the response.

        Args:
            method: NIP-47 method name (e.g. "pay_invoice", "get_balance").
            params: Optional method parameters.

        Returns:
            Parsed result dict from the wallet response.

        Raises:
            RuntimeError: If not connected or the relay misbehaves.
            NWCError: If the wallet returns an error, the response cannot be
                decrypted, or no valid response arrives within the timeout.
        """
        if not self._ws:
            raise RuntimeError("Not connected — use 'async with NWCClient(uri) as nwc:'")

        # Build the request payload
        request_payload = {"method": method}
        if params:
            request_payload["params"] = params

        # Encrypt the payload with NIP-44
        plaintext = json.dumps(request_payload)
        ciphertext = encrypt(
            sender_nsec=self._conn.secret,  # encrypt accepts hex
            recipient_npub=self._conn.wallet_pubkey,  # encrypt accepts hex
            plaintext=plaintext,
        )

        # Build and sign the NIP-47 request event (kind 23194).
        # The ['encryption', 'nip44_v2'] tag is required by NIP-47 when using
        # NIP-44 — without it, wallets must assume NIP-04.
        event = UnsignedEvent(
            kind=NWC_REQUEST_KIND,
            content=ciphertext,
            tags=[
                ["p", self._conn.wallet_pubkey],
                ["encryption", "nip44_v2"],
            ],
        )
        signed = sign_event(self._conn.secret, event)

        # Subscribe to responses tagged to our request
        sub_id = str(uuid.uuid4())[:8]
        sub_filter = {
            "kinds": [NWC_RESPONSE_KIND],
            "authors": [self._conn.wallet_pubkey],
            "#p": [self._client_pubkey],
            "#e": [signed.id],
            "since": signed.created_at - 1,
        }
        await self._ws.send(json.dumps(["REQ", sub_id, sub_filter]))

        # Publish the request
        await self._ws.send(json.dumps(["EVENT", signed.to_dict()]))

        # Wait for the response
        deadline = time.monotonic() + self._timeout
        try:
            while time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                raw = await asyncio.wait_for(self._ws.recv(), timeout=remaining)

                try:
                    data = json.loads(raw)
                except (json.JSONDecodeError, TypeError) as exc:
                    raise RuntimeError(f"Invalid JSON from relay: {exc}") from exc

                if not isinstance(data, list) or len(data) < 2:
                    continue  # unexpected message format, skip

                if data[0] == "EVENT" and data[1] == sub_id:
                    if len(data) < 3 or not isinstance(data[2], dict):
                        continue  # malformed EVENT message — keep waiting

                    # Verify the response before trusting it: correct kind,
                    # authored by the wallet, tagged to OUR request id, and a
                    # valid BIP-340 signature. Anything else (forged, replayed
                    # under this subscription, or malformed) is skipped so the
                    # loop keeps waiting for the genuine response.
                    response_event = self._validated_event(
                        data[2],
                        expected_kind=NWC_RESPONSE_KIND,
                        request_id=signed.id,
                    )
                    if response_event is None:
                        continue

                    # Decrypt the response content with the negotiated scheme
                    try:
                        response_plaintext = decrypt(
                            self._conn.secret,
                            self._conn.wallet_pubkey,
                            response_event.content,
                        )
                    except Exception as exc:
                        await self._ws.send(json.dumps(["CLOSE", sub_id]))
                        raise NWCError(
                            code="DECRYPTION_FAILED",
                            message=(
                                "Could not decrypt wallet response as NIP-44 "
                                f"(nip44_v2) — possible encryption scheme mismatch: {exc}"
                            ),
                        ) from exc

                    try:
                        result = json.loads(response_plaintext)
                    except (json.JSONDecodeError, TypeError) as exc:
                        raise RuntimeError(f"Invalid JSON in decrypted response: {exc}") from exc

                    if not isinstance(result, dict):
                        raise RuntimeError("Decrypted response is not a JSON object")

                    # Close the subscription
                    await self._ws.send(json.dumps(["CLOSE", sub_id]))

                    # Check for error
                    if "error" in result:
                        err = result["error"]
                        raise NWCError(
                            code=err.get("code", "UNKNOWN") if isinstance(err, dict) else "UNKNOWN",
                            message=err.get("message", "Unknown wallet error") if isinstance(err, dict) else str(err),
                        )

                    return result.get("result", {})

                elif data[0] == "EOSE" and data[1] == sub_id:
                    # End of stored events — keep waiting for live events
                    continue

        except asyncio.TimeoutError:
            pass

        await self._ws.send(json.dumps(["CLOSE", sub_id]))
        raise NWCError(
            code="TIMEOUT",
            message=f"No valid response from wallet within {self._timeout}s for method '{method}'",
        )

    # ── Public API ──────────────────────────────────────────────────

    async def get_info(self) -> GetInfoResponse:
        """Get wallet info and supported methods (get_info)."""
        result = await self._send_request("get_info")
        return GetInfoResponse(
            alias=result.get("alias", ""),
            color=result.get("color", ""),
            pubkey=result.get("pubkey", ""),
            network=result.get("network", ""),
            block_height=result.get("block_height", 0),
            block_hash=result.get("block_hash", ""),
            methods=result.get("methods", []),
        )

    async def get_balance(self) -> BalanceResponse:
        """Check the wallet balance in millisatoshis (get_balance)."""
        result = await self._send_request("get_balance")
        return BalanceResponse(balance=result.get("balance", 0))

    async def pay_invoice(self, invoice: str, amount: int | None = None) -> PayResponse:
        """Pay a Lightning invoice (pay_invoice).

        Args:
            invoice: Bolt11 payment request string.
            amount: Optional amount in millisatoshis (overrides invoice amount for zero-amount invoices).

        Returns:
            PayResponse with the payment preimage.
        """
        if not isinstance(invoice, str) or not invoice.strip():
            raise ValueError("invoice must be a non-empty string")
        if amount is not None:
            if not isinstance(amount, int) or amount <= 0:
                raise ValueError("amount must be a positive integer (millisatoshis)")
        params: dict[str, Any] = {"invoice": invoice}
        if amount is not None:
            params["amount"] = amount
        result = await self._send_request("pay_invoice", params)
        return PayResponse(preimage=result.get("preimage", ""))

    async def make_invoice(
        self,
        amount: int,
        description: str = "",
        description_hash: str = "",
        expiry: int | None = None,
    ) -> MakeInvoiceResponse:
        """Create a Lightning invoice (make_invoice).

        Args:
            amount: Amount in millisatoshis.
            description: Human-readable description for the invoice.
            description_hash: SHA-256 hash of the description (for long descriptions).
            expiry: Invoice expiry in seconds.

        Returns:
            MakeInvoiceResponse with invoice string and payment_hash.
        """
        if not isinstance(amount, int) or amount <= 0:
            raise ValueError("amount must be a positive integer (millisatoshis)")
        if expiry is not None and (not isinstance(expiry, int) or expiry <= 0):
            raise ValueError("expiry must be a positive integer (seconds)")
        params: dict[str, Any] = {"amount": amount}
        if description:
            params["description"] = description
        if description_hash:
            params["description_hash"] = description_hash
        if expiry is not None:
            params["expiry"] = expiry
        result = await self._send_request("make_invoice", params)
        return MakeInvoiceResponse(
            invoice=result.get("invoice", ""),
            payment_hash=result.get("payment_hash", ""),
        )

    async def lookup_invoice(
        self,
        payment_hash: str = "",
        invoice: str = "",
    ) -> LookupInvoiceResponse:
        """Look up an invoice by payment hash or bolt11 string (lookup_invoice).

        Args:
            payment_hash: Hex-encoded payment hash.
            invoice: Bolt11 payment request string.

        Returns:
            LookupInvoiceResponse with payment status.
        """
        if payment_hash and not isinstance(payment_hash, str):
            raise ValueError("payment_hash must be a string")
        if invoice and not isinstance(invoice, str):
            raise ValueError("invoice must be a string")
        params: dict[str, Any] = {}
        if payment_hash:
            params["payment_hash"] = payment_hash
        if invoice:
            params["invoice"] = invoice
        if not params:
            raise ValueError("Either payment_hash or invoice must be provided")
        result = await self._send_request("lookup_invoice", params)
        # NIP-47 has no 'paid' field — settlement is signalled by settled_at
        # (and a preimage once the payment completes).
        settled_at = result.get("settled_at")
        paid = bool(settled_at) or bool(result.get("preimage"))
        return LookupInvoiceResponse(
            invoice=result.get("invoice", ""),
            paid=paid,
            preimage=result.get("preimage"),
            settled_at=settled_at,
            payment_hash=result.get("payment_hash", ""),
            amount=result.get("amount", 0),
            fees_paid=result.get("fees_paid", 0),
            expires_at=result.get("expires_at"),
        )

    async def list_transactions(
        self,
        from_timestamp: int | None = None,
        until_timestamp: int | None = None,
        limit: int | None = None,
        offset: int | None = None,
        unpaid: bool = False,
        type: str | None = None,
    ) -> ListTransactionsResponse:
        """List past transactions (list_transactions).

        Args:
            from_timestamp: Filter transactions after this unix timestamp.
            until_timestamp: Filter transactions before this unix timestamp.
            limit: Maximum number of transactions to return.
            offset: Number of transactions to skip.
            unpaid: Include unpaid transactions.
            type: Filter by "incoming" or "outgoing".

        Returns:
            ListTransactionsResponse with list of Transaction objects.
        """
        params: dict[str, Any] = {}
        if from_timestamp is not None:
            params["from"] = from_timestamp
        if until_timestamp is not None:
            params["until"] = until_timestamp
        if limit is not None:
            params["limit"] = limit
        if offset is not None:
            params["offset"] = offset
        if unpaid:
            params["unpaid"] = True
        if type:
            params["type"] = type
        result = await self._send_request("list_transactions", params)

        transactions = []
        for tx in result.get("transactions", []):
            transactions.append(
                Transaction(
                    type=tx.get("type", ""),
                    invoice=tx.get("invoice", ""),
                    amount=tx.get("amount", 0),
                    fees_paid=tx.get("fees_paid", 0),
                    created_at=tx.get("created_at", 0),
                    settled_at=tx.get("settled_at"),
                    payment_hash=tx.get("payment_hash", ""),
                    preimage=tx.get("preimage", ""),
                    description=tx.get("description", ""),
                )
            )

        return ListTransactionsResponse(transactions=transactions)
