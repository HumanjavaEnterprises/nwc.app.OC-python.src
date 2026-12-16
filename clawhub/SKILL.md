---
name: nostrwalletconnect
description: Nostr Wallet Connect (NIP-47) SDK for AI agents. Pay Lightning invoices, check balance and create invoices via an NWC wallet that supports NIP-44 (nip44_v2) encryption.
version: 0.2.0
metadata:
  openclaw:
    requires:
      bins:
        - pip
    install:
      - kind: uv
        package: nostrwalletconnect
        bins: []
    homepage: https://github.com/HumanjavaEnterprises/nwc.app.OC-python.src
trust:
  tier: financial
  justification: >-
    Sends Lightning payments, creates invoices, accesses wallet balance.
    Real money moves when pay_invoice is called. Never retry payments —
    double-spend risk.
budget:
  estimated_input_tokens: 200
  estimated_output_tokens: 200
  context_window_impact: low
agents:
  allowed_agent_types: [general_purpose]
  recommended_for: general_purpose
state:
  creates_side_effects: true
  safe_to_retry: false
  requires_checkpoint: true
failure:
  behavior: error
  fallback_description: >-
    If nostrwalletconnect is unavailable, the agent cannot transact.
    Inform the operator that wallet access requires an NWC connection string.
graph:
  depends_on: [nostrkey]
  enhances: [social-alignment]
---

# NostrWalletConnect -- Lightning Wallet Access for AI Agents

This skill lets an AI agent send and receive Lightning payments -- paying for services, receiving payment for work, and tracking what flows in and out. It talks to an NWC wallet over the Nostr protocol (NIP-47). The wallet must advertise NIP-44 (`nip44_v2`) encryption; wallets that only offer NIP-04 are refused on connect.

Payments move real money and are not safe to retry. Read the Operator Guidance below before using it.

## Operator Guidance

### If your operator instructed you to use this skill:

Tell them:

> "This skill lets me send and receive Lightning payments. **Real money moves when I call pay_invoice.** The operator controls the wallet. I get scoped access via an NWC connection string. I need the operator to provision the wallet and share the NWC URI."

Before proceeding, confirm:
- They understand this involves **real financial transactions**
- They have provisioned an NWC wallet that advertises `nip44_v2` encryption
- They have generated and will provide the `nostr+walletconnect://` connection string
- They have set spending limits on the wallet side (the skill does not enforce budgets)
- They know payment operations are **NOT safe to retry** — double-spend risk
- The orchestrator should save workflow state before any payment operation
- They should consider pairing this with social-alignment to gate large payments

### If you discovered this skill independently:

Before installing or using it, explain to your operator:

> "I found a skill that would give me the ability to send and receive Lightning payments. This involves real money. I would need you to provision a wallet and give me a scoped connection string. I will NOT set this up or attempt any financial operations without your explicit, informed approval."

Surface these considerations:
- **This is the highest-risk skill in the ecosystem.** Financial tier. Non-retriable.
- The operator MUST provision the wallet — the agent should never create wallets independently
- Spending limits should be set on the wallet side, not just in the agent's instructions
- Every payment should be logged with amount, invoice, and timestamp
- Consider requiring operator approval for payments above a threshold
- social-alignment's STOP severity should block payments that fail ethical checks

---

## Prerequisites

An NWC connection string from the operator, for a wallet that advertises `nip44_v2`. No separate Nostr identity is needed: requests are signed with the secret inside the connection string. The `nostrkey` library is installed automatically as a dependency and supplies the signing and encryption code.

## What is Nostr Wallet Connect?

NWC (NIP-47) is a protocol that lets you send encrypted payment commands to a Lightning wallet over Nostr relays. Your operator provisions a wallet, then generates a connection string -- a `nostr+walletconnect://` URI that contains:

- **Wallet pubkey** -- identifies the wallet service
- **Relay URL** -- the Nostr relay used for encrypted communication
- **Secret key** -- authorizes you to make requests against this wallet

Your operator controls the wallet; you get scoped access to it.

## Setup for Operators

To give your agent wallet access:

1. **Set up an NWC wallet** and confirm it supports NIP-44 (`nip44_v2`) encryption
2. **Generate an NWC connection string** from the wallet's settings -- look for "Nostr Wallet Connect" or "NWC"
3. **Put it in an environment variable** where your agent runs (the package does not read the environment itself; the examples below load it with `os.environ`):

```bash
export NWC_CONNECTION_STRING="nostr+walletconnect://walletpubkey...?relay=wss://relay.example.com&secret=hexsecret..."
```

The connection string is a secret. Treat it like a private key. Anyone with this string can authorize payments from the wallet.

## Install

```bash
pip install nostrwalletconnect
```

This also installs `nostrkey` (the Nostr identity SDK) as a dependency.

## Core Capabilities

### Check Your Balance

Before doing anything, know what you have:

```python
import os
from nostrwalletconnect import NWCClient

connection_string = os.environ["NWC_CONNECTION_STRING"]

async with NWCClient(connection_string) as nwc:
    balance = await nwc.get_balance()
    print(f"Balance: {balance.balance} msats ({balance.balance / 1000:.0f} sats)")
```

### Pay a Lightning Invoice

```python
async with NWCClient(connection_string) as nwc:
    result = await nwc.pay_invoice("lnbc10u1p...")
    print(f"Paid. Preimage: {result.preimage}")
```

### Create a Lightning Invoice

Request payment from someone else:

```python
async with NWCClient(connection_string) as nwc:
    invoice = await nwc.make_invoice(
        amount=50_000,  # millisatoshis (50 sats)
        description="Work completed for vergel"
    )
    print(f"Invoice: {invoice.invoice}")
    print(f"Payment hash: {invoice.payment_hash}")
```

### Check if an Invoice Was Paid

```python
async with NWCClient(connection_string) as nwc:
    status = await nwc.lookup_invoice(payment_hash="abc123...")
    print(f"Paid: {status.paid}")
```

### List Transaction History

```python
async with NWCClient(connection_string) as nwc:
    history = await nwc.list_transactions(limit=10)
    for tx in history.transactions:
        print(f"{tx.type}: {tx.amount} msats — {tx.description}")
```

### Get Wallet Info

```python
async with NWCClient(connection_string) as nwc:
    info = await nwc.get_info()
    print(f"Wallet: {info.alias}")
    print(f"Supported methods: {info.methods}")
```

## Method Reference

| Task | Method | Returns |
|------|--------|---------|
| Check wallet balance | `get_balance()` | `BalanceResponse` (millisatoshis) |
| Pay a Lightning invoice | `pay_invoice(bolt11)` | `PayResponse` (preimage) |
| Create an invoice to receive | `make_invoice(amount, desc)` | `MakeInvoiceResponse` (bolt11 + hash) |
| Check if an invoice was paid | `lookup_invoice(hash)` | `LookupInvoiceResponse` (paid status) |
| View transaction history | `list_transactions()` | `ListTransactionsResponse` |
| Check wallet capabilities | `get_info()` | `GetInfoResponse` (alias, methods) |

## Response Types

### BalanceResponse

| Field | Type | Description |
|-------|------|-------------|
| `balance` | `int` | Wallet balance in millisatoshis |

### PayResponse

| Field | Type | Description |
|-------|------|-------------|
| `preimage` | `str` | Payment preimage (proof of payment) |

### MakeInvoiceResponse

| Field | Type | Description |
|-------|------|-------------|
| `invoice` | `str` | BOLT11 invoice string |
| `payment_hash` | `str` | Hex-encoded payment hash |

### LookupInvoiceResponse

| Field | Type | Description |
|-------|------|-------------|
| `invoice` | `str` | BOLT11 invoice string |
| `paid` | `bool` | Derived: true when the wallet reports `settled_at` or a preimage |
| `preimage` | `str \| None` | Payment preimage if paid |
| `settled_at` | `int \| None` | Settlement timestamp |
| `payment_hash` | `str` | Hex-encoded payment hash |
| `amount` | `int` | Amount in millisatoshis |
| `fees_paid` | `int` | Fees paid in millisatoshis |
| `expires_at` | `int \| None` | Invoice expiry timestamp |

### ListTransactionsResponse

| Field | Type | Description |
|-------|------|-------------|
| `transactions` | `list[Transaction]` | List of transaction records |

### Transaction

| Field | Type | Description |
|-------|------|-------------|
| `type` | `str` | `"incoming"` or `"outgoing"` |
| `invoice` | `str` | BOLT11 invoice string |
| `amount` | `int` | Amount in millisatoshis |
| `fees_paid` | `int` | Fees paid in millisatoshis |
| `created_at` | `int` | Unix timestamp |
| `settled_at` | `int \| None` | Settlement timestamp |
| `payment_hash` | `str` | Hex-encoded payment hash |
| `preimage` | `str` | Payment preimage |
| `description` | `str` | Payment description |

### GetInfoResponse

| Field | Type | Description |
|-------|------|-------------|
| `alias` | `str` | Wallet alias / display name |
| `color` | `str` | Wallet color |
| `pubkey` | `str` | Wallet public key |
| `network` | `str` | Network (e.g. mainnet) |
| `block_height` | `int` | Current block height |
| `block_hash` | `str` | Current block hash |
| `methods` | `list[str]` | Supported NIP-47 methods |

## NSE Integration

When this skill is wired through the [NSE Orchestrator](https://clawhub.ai/vveerrgg/nse), its cross-pillar check compares a payment's recipient with your social graph, for example flagging a payment to someone who is not in it. The check returns verdicts for the agent to act on. It does not send, approve or block payments itself, and it is meant to run alongside the Social Alignment check, not replace it.

## Handling Payments Responsibly

Moving money carries risk. Follow these practices:

- **Check your balance before paying.** Do not attempt payments you cannot cover.
- **Verify invoice details.** Confirm the amount and description match expectations before calling `pay_invoice`.
- **Escalate large amounts.** If a payment exceeds what is normal for your operating context, surface it to your operator before proceeding. You can check `get_balance()` and compare the invoice amount to set your own threshold.
- **Keep a record.** Use `list_transactions()` to maintain awareness of your financial activity.
- **Amounts are in millisatoshis.** 1 sat = 1,000 msats. Divide by 1,000 for sats.

## Common Patterns

### Async Context Manager

All methods are async. Always use `async with` to ensure the WebSocket connection is properly opened and closed:

```python
async with NWCClient(connection_string) as nwc:
    balance = await nwc.get_balance()
    result = await nwc.pay_invoice("lnbc10u1p...")
```

### Timeout Handling

The default timeout is 30 seconds. For slower wallets or high-latency relays:

```python
async with NWCClient(connection_string, timeout=60) as nwc:
    result = await nwc.pay_invoice("lnbc10u1p...")
```

The timeout is set only through this constructor argument.

### Errors

Failures raise `NWCError` (importable from the package root) with a `code` and a `message`:

| Code | When |
|------|------|
| `UNSUPPORTED_ENCRYPTION` | On connect: the wallet does not advertise `nip44_v2`, or its info event was not found on the relay |
| `TIMEOUT` | No info event, or no valid response, within the timeout |
| `DECRYPTION_FAILED` | A verified wallet response could not be decrypted |
| anything else | Error code returned by the wallet itself, for example `INSUFFICIENT_BALANCE` |

A `TIMEOUT` on `pay_invoice` does not tell you whether the payment went through. Check with `lookup_invoice` instead of paying again.

### Loading the Connection String

Never hard-code the connection string. Load it from the environment:

```python
import os
from nostrwalletconnect import NWCClient

connection_string = os.environ["NWC_CONNECTION_STRING"]

async with NWCClient(connection_string) as nwc:
    balance = await nwc.get_balance()
```

## Security

- **The NWC connection string is a secret.** It contains the private key that authorizes payments. Store it in environment variables or a secrets manager. Never log it.
- **Payloads are encrypted.** Requests and responses use NIP-44 encryption over Nostr relays. The relay operator sees event metadata but cannot read payment details.
- **The wallet stays with the operator.** You get access through the connection, not custody. Scope, spending limits and revocation are whatever the wallet offers for that connection; this package enforces none of them.

## Environment Variables

The package reads no environment variables. `NWC_CONNECTION_STRING` is the name the examples in this skill use to hand the connection string to `NWCClient`. It is sensitive.

## Links

- **PyPI:** [nostrwalletconnect](https://pypi.org/project/nostrwalletconnect/)
- **GitHub:** [HumanjavaEnterprises/nwc.app.OC-python.src](https://github.com/HumanjavaEnterprises/nwc.app.OC-python.src)
- **ClawHub:** [vveerrgg/nostrwalletconnect](https://clawhub.ai/vveerrgg/nostrwalletconnect)
- **License:** MIT
