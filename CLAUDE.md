# CLAUDE.md — nostrwalletconnect

## What this is
Nostr Wallet Connect (NIP-47) SDK — pay invoices, check balance, create invoices. Part of the open-source OpenClaw Nostr toolkit. MIT licensed.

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
- Python + pyproject (hatchling). The only declared runtime dependency is `nostrkey` (signing and NIP-44 encryption); `websockets` is imported directly but arrives through `nostrkey`.
- The client requires the wallet to advertise `nip44_v2`; there is no NIP-04 fallback. Failures surface as `NWCError` with a `code`.
- Public, MIT-licensed, open source.
