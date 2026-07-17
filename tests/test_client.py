"""Tests for NWCClient — NIP-47 compliance, response verification, no live network."""

from __future__ import annotations

import asyncio
import json

import pytest

from nostrkey.crypto import encrypt
from nostrkey.events import UnsignedEvent, sign_event
from nostrkey.keys import private_key_to_public_key

from nostrwalletconnect.client import (
    NWC_INFO_KIND,
    NWC_REQUEST_KIND,
    NWC_RESPONSE_KIND,
    NWCClient,
)
from nostrwalletconnect.types import NWCError

CLIENT_SK = "7f" * 32
WALLET_SK = "3a" * 32
ATTACKER_SK = "5c" * 32
CLIENT_PK = private_key_to_public_key(CLIENT_SK)
WALLET_PK = private_key_to_public_key(WALLET_SK)
RELAY = "wss://relay.example.com"
URI = f"nostr+walletconnect://{WALLET_PK}?relay={RELAY}&secret={CLIENT_SK}"


# ── Fixtures / helpers ──────────────────────────────────────────────


class FakeWS:
    """Scripted relay websocket. responder(msg) returns replies to enqueue."""

    def __init__(self, responder):
        self.responder = responder
        self.sent: list = []
        self.queue: asyncio.Queue = asyncio.Queue()
        self.closed = False

    async def send(self, raw: str):
        msg = json.loads(raw)
        self.sent.append(msg)
        for reply in self.responder(msg) or []:
            await self.queue.put(json.dumps(reply))

    async def recv(self) -> str:
        return await self.queue.get()

    async def close(self):
        self.closed = True

    def published_requests(self) -> list[dict]:
        """All kind-23194 events the client published."""
        return [
            m[1]
            for m in self.sent
            if m[0] == "EVENT" and isinstance(m[1], dict) and m[1].get("kind") == NWC_REQUEST_KIND
        ]


def make_info_event(schemes: str | None = "nip44_v2 nip04", sk: str = WALLET_SK) -> dict:
    """Build a signed kind-13194 wallet info event."""
    tags = [["encryption", schemes]] if schemes is not None else []
    ev = sign_event(
        sk,
        UnsignedEvent(
            kind=NWC_INFO_KIND,
            content="pay_invoice get_balance make_invoice lookup_invoice",
            tags=tags,
        ),
    )
    return ev.to_dict()


def make_wallet_response(
    request_event: dict,
    result: dict,
    *,
    sk: str = WALLET_SK,
    kind: int = NWC_RESPONSE_KIND,
    e_tag: str | None = None,
) -> dict:
    """Build a signed, NIP-44-encrypted kind-23195 wallet response event."""
    content = encrypt(sk, CLIENT_PK, json.dumps({"result_type": "test", "result": result}))
    ev = sign_event(
        sk,
        UnsignedEvent(
            kind=kind,
            content=content,
            tags=[["p", CLIENT_PK], ["e", e_tag or request_event["id"]]],
        ),
    )
    return ev.to_dict()


def make_responder(result: dict, info_schemes: str | None = "nip44_v2 nip04", pre_events=None):
    """Relay behavior: answer the info REQ, EOSE the response REQ, and answer
    each published request — optionally preceded by forged events built by
    the callables in pre_events (each called with the request event dict)."""

    state = {"sub_id": None}

    def responder(msg):
        if msg[0] == "REQ":
            sub_id, flt = msg[1], msg[2]
            if NWC_INFO_KIND in flt.get("kinds", []):
                replies = []
                if info_schemes != "ABSENT":
                    replies.append(["EVENT", sub_id, make_info_event(info_schemes)])
                replies.append(["EOSE", sub_id])
                return replies
            state["sub_id"] = sub_id
            return [["EOSE", sub_id]]
        if msg[0] == "EVENT":
            req = msg[1]
            replies = []
            for build in pre_events or []:
                replies.append(["EVENT", state["sub_id"], build(req)])
            replies.append(["EVENT", state["sub_id"], make_wallet_response(req, result)])
            return replies
        return []

    return responder


def connected_client(responder) -> tuple[NWCClient, FakeWS]:
    """Client wired to a FakeWS, bypassing the network connect."""
    client = NWCClient(URI, timeout=2)
    ws = FakeWS(responder)
    client._ws = ws
    return client, ws


def patch_connect(monkeypatch, ws: FakeWS):
    async def fake_connect(uri):
        assert uri == RELAY
        return ws

    monkeypatch.setattr("nostrwalletconnect.client.websockets.connect", fake_connect)


# ── Bug 1: encryption negotiation ───────────────────────────────────


class TestEncryptionNegotiation:
    async def test_request_carries_nip44_encryption_tag(self, monkeypatch):
        ws = FakeWS(make_responder({"balance": 21_000}))
        patch_connect(monkeypatch, ws)

        async with NWCClient(URI, timeout=2) as nwc:
            balance = await nwc.get_balance()

        assert balance.balance == 21_000
        requests = ws.published_requests()
        assert len(requests) == 1
        assert ["encryption", "nip44_v2"] in requests[0]["tags"]
        assert ["p", WALLET_PK] in requests[0]["tags"]

    async def test_connect_raises_when_info_event_lacks_nip44(self, monkeypatch):
        ws = FakeWS(make_responder({}, info_schemes="nip04"))
        patch_connect(monkeypatch, ws)

        with pytest.raises(NWCError) as exc_info:
            async with NWCClient(URI, timeout=2):
                pass

        assert exc_info.value.code == "UNSUPPORTED_ENCRYPTION"
        assert "NIP-04" in exc_info.value.message
        assert ws.closed  # connection torn down on failure

    async def test_connect_raises_when_info_event_has_no_encryption_tag(self, monkeypatch):
        # Info event exists but has no encryption tag → NIP-04 default → refuse
        ws = FakeWS(make_responder({}, info_schemes=None))
        patch_connect(monkeypatch, ws)

        with pytest.raises(NWCError) as exc_info:
            async with NWCClient(URI, timeout=2):
                pass
        assert exc_info.value.code == "UNSUPPORTED_ENCRYPTION"

    async def test_connect_raises_when_info_event_missing(self, monkeypatch):
        ws = FakeWS(make_responder({}, info_schemes="ABSENT"))
        patch_connect(monkeypatch, ws)

        with pytest.raises(NWCError) as exc_info:
            async with NWCClient(URI, timeout=2):
                pass
        assert exc_info.value.code == "UNSUPPORTED_ENCRYPTION"
        assert "not found" in exc_info.value.message

    async def test_connect_succeeds_when_nip44_advertised(self, monkeypatch):
        ws = FakeWS(make_responder({}))
        patch_connect(monkeypatch, ws)

        async with NWCClient(URI, timeout=2) as nwc:
            assert nwc._negotiated_encryption == "nip44_v2"


# ── Bug 2: lookup_invoice paid derivation ───────────────────────────


class TestLookupInvoice:
    async def test_paid_true_when_settled(self):
        result = {
            "invoice": "lnbc10n1...",
            "settled_at": 1_700_000_123,
            "preimage": "ab" * 32,
            "payment_hash": "cd" * 32,
            "amount": 1_000,
            "fees_paid": 10,
            "expires_at": 1_700_086_400,
        }
        client, _ = connected_client(make_responder(result))
        resp = await client.lookup_invoice(payment_hash="cd" * 32)

        assert resp.paid is True
        assert resp.settled_at == 1_700_000_123
        assert resp.preimage == "ab" * 32
        assert resp.payment_hash == "cd" * 32
        assert resp.amount == 1_000
        assert resp.fees_paid == 10
        assert resp.expires_at == 1_700_086_400

    async def test_paid_true_with_preimage_only(self):
        result = {"invoice": "lnbc10n1...", "preimage": "ef" * 32}
        client, _ = connected_client(make_responder(result))
        resp = await client.lookup_invoice(invoice="lnbc10n1...")
        assert resp.paid is True

    async def test_paid_false_when_unsettled(self):
        result = {
            "invoice": "lnbc10n1...",
            "payment_hash": "cd" * 32,
            "amount": 1_000,
            "expires_at": 1_700_086_400,
        }
        client, _ = connected_client(make_responder(result))
        resp = await client.lookup_invoice(invoice="lnbc10n1...")

        assert resp.paid is False
        assert resp.settled_at is None
        assert resp.preimage is None


# ── Bug 3: response event verification ──────────────────────────────


def forged_wrong_pubkey(req: dict) -> dict:
    """Response signed by an attacker key, not the wallet."""
    return make_wallet_response(req, {"balance": 666}, sk=ATTACKER_SK)


def forged_wrong_e_tag(req: dict) -> dict:
    """Replayed response tagged to a different (old) request id."""
    return make_wallet_response(req, {"balance": 666}, e_tag="ee" * 32)


def forged_bad_sig(req: dict) -> dict:
    """Wallet-authored-looking response with an invalid signature."""
    ev = make_wallet_response(req, {"balance": 666})
    ev["sig"] = "00" * 64
    return ev


def forged_wrong_kind(req: dict) -> dict:
    """Correctly signed event of the wrong kind."""
    return make_wallet_response(req, {"balance": 666}, kind=1)


def forged_tampered_content(req: dict) -> dict:
    """Signed response whose content was modified after signing."""
    ev = make_wallet_response(req, {"balance": 666})
    ev["content"] = ev["content"][:-4] + "AAA="
    return ev


class TestResponseVerification:
    @pytest.mark.parametrize(
        "forge",
        [
            forged_wrong_pubkey,
            forged_wrong_e_tag,
            forged_bad_sig,
            forged_wrong_kind,
            forged_tampered_content,
        ],
        ids=["wrong-pubkey", "wrong-e-tag", "bad-sig", "wrong-kind", "tampered-content"],
    )
    async def test_forged_response_skipped_genuine_wins(self, forge):
        client, _ = connected_client(make_responder({"balance": 42}, pre_events=[forge]))
        balance = await client.get_balance()
        assert balance.balance == 42  # forged value 666 never surfaced

    async def test_only_forged_responses_time_out(self):
        def responder(msg):
            if msg[0] == "REQ":
                responder.sub_id = msg[1]
                return [["EOSE", msg[1]]]
            if msg[0] == "EVENT":
                return [["EVENT", responder.sub_id, forged_wrong_pubkey(msg[1])]]
            return []

        client, _ = connected_client(responder)
        client._timeout = 1
        with pytest.raises(NWCError) as exc_info:
            await client.get_balance()
        assert exc_info.value.code == "TIMEOUT"

    async def test_undecryptable_response_raises_descriptive_error(self):
        def garbage_response(req: dict) -> dict:
            ev = sign_event(
                WALLET_SK,
                UnsignedEvent(
                    kind=NWC_RESPONSE_KIND,
                    content="not-nip44-ciphertext",
                    tags=[["p", CLIENT_PK], ["e", req["id"]]],
                ),
            )
            return ev.to_dict()

        def responder(msg):
            if msg[0] == "REQ":
                responder.sub_id = msg[1]
                return [["EOSE", msg[1]]]
            if msg[0] == "EVENT":
                return [["EVENT", responder.sub_id, garbage_response(msg[1])]]
            return []

        client, _ = connected_client(responder)
        with pytest.raises(NWCError) as exc_info:
            await client.get_balance()
        assert exc_info.value.code == "DECRYPTION_FAILED"
        assert "nip44" in exc_info.value.message.lower()


# ── NWCError behavior ───────────────────────────────────────────────


class TestNWCErrorException:
    def test_is_raisable_exception(self):
        with pytest.raises(NWCError) as exc_info:
            raise NWCError(code="INTERNAL", message="boom")
        assert exc_info.value.code == "INTERNAL"
        assert "INTERNAL: boom" in str(exc_info.value)

    async def test_wallet_error_response_raises(self):
        def responder(msg):
            if msg[0] == "REQ":
                responder.sub_id = msg[1]
                return [["EOSE", msg[1]]]
            if msg[0] == "EVENT":
                req = msg[1]
                content = encrypt(
                    WALLET_SK,
                    CLIENT_PK,
                    json.dumps(
                        {"error": {"code": "INSUFFICIENT_BALANCE", "message": "not enough"}}
                    ),
                )
                ev = sign_event(
                    WALLET_SK,
                    UnsignedEvent(
                        kind=NWC_RESPONSE_KIND,
                        content=content,
                        tags=[["p", CLIENT_PK], ["e", req["id"]]],
                    ),
                )
                return [["EVENT", responder.sub_id, ev.to_dict()]]
            return []

        client, _ = connected_client(responder)
        with pytest.raises(NWCError) as exc_info:
            await client.get_balance()
        assert exc_info.value.code == "INSUFFICIENT_BALANCE"
