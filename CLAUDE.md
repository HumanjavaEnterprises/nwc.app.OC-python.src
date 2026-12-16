# CLAUDE.md — nostrwalletconnect

## What this is
Nostr Wallet Connect (NIP-47) SDK — pay invoices, check balance, create invoices. Part of NSE (Nostr Secure Enclave), see https://nse.dev. MIT licensed.

## Install
```
pip install nostrwalletconnect
```

## Develop
```
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m pytest -q     # tests
python -m build         # sdist + wheel
```

## Layout
- `src/nostrwalletconnect/` — package source
- `tests/` — pytest suite
- `clawhub/` — ClawHub skill metadata (SKILL.md, metadata.json)

## Conventions
- Python + pyproject (hatchling). Declared runtime dependencies are `nostrkey` (signing and NIP-44 encryption) and `websockets` (imported directly by `client.py`; range matches nostrkey's).
- The client requires the wallet to advertise `nip44_v2`; there is no NIP-04 fallback. Failures surface as `NWCError` with a `code`.
- Public, MIT-licensed, open source.
