"""`defios reads`: live card reads and balances at the latest block, without replaying the role.

`sync` rebuilds the whole book (role replay, permission checks, queues) and takes a minute or more.
`reads` is the fast, read-only half: the same card `reads:` and token balances, all pinned to one
block, in a couple of seconds. Meant for watchers (health factors, share prices, exit liquidity)
and quick "what's it at now?" questions. It never says what the role allows: use `check` / `state`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .catalog import Catalog
from .chain import ChainError
from .config import Config, VaultConfig


def watched_protocols(cfg: Config, vault: VaultConfig, protocols: list[str] | None = None) -> list[str]:
    """Explicit list, else defios.yaml `protocols`, else the cards the last sync found in the role."""
    if protocols:
        return list(protocols)
    if vault.protocols:
        return list(vault.protocols)
    book = Path(cfg.books_dir) / vault.name / "book.yaml"
    if not book.exists():
        raise FileNotFoundError(f"{book} not found; run `defios sync` once (or pass --protocol)")
    return list((yaml.safe_load(book.read_text()) or {}).get("uses", {}).keys())


def live_reads(cfg: Config, vault: VaultConfig, catalog: Catalog, rpc, protocols: list[str] | None = None,
               balances: bool = True) -> dict[str, Any]:
    if rpc is None:
        raise ChainError("defios reads needs RPC_URL")
    from .balances import vault_balances
    from .sync import run_reads
    protos = watched_protocols(cfg, vault, protocols)
    block = rpc.block_number()
    out: dict[str, Any] = {"vault": vault.name, "chain_id": vault.chain_id, "block": block,
                           "protocols": protos, "reads": run_reads(catalog, protos, vault, rpc, block=block)}
    if balances:
        out["balances"] = vault_balances(catalog, protos, vault, rpc, block=block)
    return out


def summarize(r: dict) -> str:
    lines = [f"{r['vault']} live reads at block {r['block']}"]
    for t in (r.get("balances") or {}).get("tokens", []):
        if t.get("raw"):
            a = t.get("assets") or {}
            under = f"  = {a['value']:.6g} {a.get('asset_name') or a.get('asset')}" if "value" in a else ""
            lines.append(f"  {t.get('symbol') or t['name']} ({t['name']}): {t['value']:.6g}{under}")
    for proto, rs in r["reads"].items():
        for rid, v in rs.items():
            if "value" in v or "raw" in v:
                lines.append(f"  {proto}.{rid}: {v.get('value', v.get('raw'))}")
            elif "error" in v:
                lines.append(f"  {proto}.{rid}: error {v['error'][:80]}")
    return "\n".join(lines)
