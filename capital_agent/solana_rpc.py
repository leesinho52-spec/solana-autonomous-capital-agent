"""Read-only Solana Devnet JSON-RPC client with deterministic offline fallback."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable


SOLANA_DEVNET_RPC_URL = "https://api.devnet.solana.com"
LAMPORTS_PER_SOL = 1_000_000_000

TransportFn = Callable[[str, dict[str, Any], float], dict[str, Any]]


@dataclass(frozen=True)
class RpcSnapshot:
    """Read-only Solana cluster snapshot attached to every audit report."""

    cluster: str
    rpc_url: str
    live_rpc: bool
    health: str
    slot: int
    blockhash: str
    lamports: int
    sol_balance: float
    fetched_at_utc: str
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def default_offline_snapshot(
    wallet_pubkey: str,
    rpc_url: str = SOLANA_DEVNET_RPC_URL,
    error: str | None = None,
) -> RpcSnapshot:
    """Return a deterministic offline snapshot when RPC is disabled or unreachable."""
    del wallet_pubkey  # signature consistency with live fetch
    return RpcSnapshot(
        cluster="devnet-offline-fallback",
        rpc_url=rpc_url,
        live_rpc=False,
        health="offline_fallback",
        slot=345_000_000,
        blockhash="OfflineSnapshotBlockhash11111111111111111111",
        lamports=2_500_000_000,
        sol_balance=2.5,
        fetched_at_utc="2026-12-07T00:00:00Z",
        error=error,
    )


def _urllib_transport(rpc_url: str, payload: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        rpc_url,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "capital-agent-solana/0.1"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


class SolanaRpcClient:
    """Minimal zero-dependency JSON-RPC client for read-only Solana Devnet queries."""

    def __init__(
        self,
        rpc_url: str = SOLANA_DEVNET_RPC_URL,
        timeout_sec: float = 5.0,
        transport: TransportFn | None = None,
    ) -> None:
        self.rpc_url = rpc_url
        self.timeout_sec = timeout_sec
        self._transport: TransportFn = transport or _urllib_transport
        self._req_id = 0

    def rpc_call(self, method: str, params: list[Any] | None = None) -> Any:
        self._req_id += 1
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self._req_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params

        response = self._transport(self.rpc_url, payload, self.timeout_sec)
        if "error" in response and response["error"] is not None:
            raise RuntimeError(f"RPC error on {method}: {response['error']}")
        if "result" not in response:
            raise RuntimeError(f"Malformed RPC response on {method}: missing result")
        return response["result"]

    def get_health(self) -> str:
        result = self.rpc_call("getHealth")
        return str(result)

    def get_slot(self) -> int:
        return int(self.rpc_call("getSlot"))

    def get_latest_blockhash(self) -> str:
        result = self.rpc_call("getLatestBlockhash", [{"commitment": "confirmed"}])
        if isinstance(result, dict):
            value = result.get("value", {})
            if isinstance(value, dict) and "blockhash" in value:
                return str(value["blockhash"])
        raise RuntimeError(f"Unexpected getLatestBlockhash payload: {result}")

    def get_balance_lamports(self, pubkey: str) -> int:
        result = self.rpc_call("getBalance", [pubkey, {"commitment": "confirmed"}])
        if isinstance(result, dict) and "value" in result:
            return int(result["value"])
        raise RuntimeError(f"Unexpected getBalance payload: {result}")

    def fetch_snapshot(self, pubkey: str, fallback_on_error: bool = True) -> RpcSnapshot:
        try:
            health = self.get_health()
            slot = self.get_slot()
            blockhash = self.get_latest_blockhash()
            lamports = self.get_balance_lamports(pubkey)
            now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            return RpcSnapshot(
                cluster="devnet",
                rpc_url=self.rpc_url,
                live_rpc=True,
                health=health,
                slot=slot,
                blockhash=blockhash,
                lamports=lamports,
                sol_balance=round(lamports / LAMPORTS_PER_SOL, 9),
                fetched_at_utc=now_utc,
                error=None,
            )
        except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError) as exc:
            if not fallback_on_error:
                raise
            return default_offline_snapshot(
                wallet_pubkey=pubkey,
                rpc_url=self.rpc_url,
                error=str(exc),
            )
