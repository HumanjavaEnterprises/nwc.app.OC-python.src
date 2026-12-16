"""NostrWalletConnect: Nostr Wallet Connect (NIP-47) SDK for AI agents."""

from nostrwalletconnect.client import NWCClient
from nostrwalletconnect.connection import NWCConnection
from nostrwalletconnect.types import NWCError

__version__ = "0.2.2"
__all__ = [
    "NWCClient",
    "NWCConnection",
    "NWCError",
]
