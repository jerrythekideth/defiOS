"""The protocol registry: what an address is, how sure we are, and how it links to others.

Two layers share the catalog:

* the **registry** (this module) answers "what is 0x…?": every card contract with
  a concrete address is a record (chain, address, protocol, name, category,
  sources, onchain proofs, edges, trust status);
* the **cards** answer "what do I call to do X?" (catalog.py, plan.py).

Trust (see catalog/REGISTRY.md):

* ``verified``: two independent source kinds, or one source plus a passing
  onchain proof (``defios registry verify`` runs them and writes
  catalog/registry.proofs.json);
* ``unverified``: shown, never acted on;
* ``conflict``: two protocols claim the address, a proof fails, there is no code,
  or a human marked it. A human resolves it; nothing here does;
* ``retired``: history only.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from eth_abi import decode as abi_decode
from eth_abi import encode as abi_encode
from eth_utils import is_address, keccak, to_checksum_address

from .catalog import Catalog, CardError, parse_signature
from .chain import ChainError

SCHEMA = "defios.registry/1"
PROOFS_FILE = "registry.proofs.json"
INDEX_FILE = "index.json"
ACTIONS_FILE = "ACTIONS.md"
TOKENS_FILE = "TOKENS.md"
SELF = "$self"

CATEGORIES = {
    # entry points
    "market", "vault", "staking", "router", "bridge", "minter", "queue", "adapter", "spender", "escrow",
    # tokens
    "token", "receipt", "debt", "reward", "governance",
    # dependencies
    "oracle", "price_feed", "rate_model", "config", "proxy_admin", "timelock", "multisig", "keeper",
}

# authoring key on a contract (`edges: {underlying: X}`) -> (relation, direction).
# "in": the edge is (X, relation, this); "out": (this, relation, X).
EDGE_KEYS = {
    "underlying": ("underlying_of", "in"),
    "receipt": ("receipt_of", "in"),
    "debt": ("debt_of", "in"),
    "admin": ("admin_of", "in"),
    "owner": ("owner_of", "in"),
    "spender": ("spender_for", "in"),
    "priced_by": ("priced_by", "out"),
    "reads_from": ("reads_from", "out"),
    "bridges_to": ("bridges_to", "out"),
}
RELATIONS = {r for r, _ in EDGE_KEYS.values()} | {"upgrades"}

# Who said this address is what. Independent = different kinds. `card` is the card
# author (implicit on every record).
SOURCE_KINDS = {"card", "docs", "explorer", "address-book", "payload", "audit"}

STATUSES = ("verified", "unverified", "conflict", "retired")
TOKEN_LIKE = {"token", "receipt", "debt", "reward", "governance", "vault", "staking"}

EIP1967 = {
    "implementation": "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc",
    "admin": "0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103",
    "beacon": "0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50",
}


class RegistryError(ValueError):
    pass


CHAIN_NAMES = {1: "ethereum", 10: "optimism", 999: "hyperevm", 5042: "arc", 8453: "base", 9745: "plasma",
               42161: "arbitrum", 43114: "avalanche"}
# Display order: Ethereum first, then by DeFi TVL (DefiLlama, Dec 2026). Only orders pages; changes nothing else.
CHAIN_ORDER = [1, 8453, 999, 42161, 5042, 43114, 10, 9745]
CATALOG_README = "README.md"


def chain_rank(chain_id: int) -> int:
    return CHAIN_ORDER.index(chain_id) if chain_id in CHAIN_ORDER else len(CHAIN_ORDER) + chain_id


def key(chain_id: int, address: str) -> str:
    return f"{int(chain_id)}:{address.lower()}"


@dataclass
class Record:
    chain_id: int
    address: str  # checksum
    protocol: str
    name: str
    category: str | None
    kind: str | None
    aliases: list[str]
    sources: list[tuple[str, str]]  # (kind, detail)
    proofs: list[dict]
    edges: dict
    status_set: str | None  # `status:` written in the card (conflict / retired)
    note: str = ""
    eoa: bool = False  # a key-held account (keeper, multisig signer): code is a conflict, not its absence
    title: str | None = None  # the contract's onchain name(), as written in the card

    @property
    def key(self) -> str:
        return key(self.chain_id, self.address)

    @property
    def ref(self) -> str:
        return f"{self.protocol}.{self.name}"


@dataclass
class Proof:
    id: str
    target: str  # address the read is sent to
    sig: str
    args: list
    out_types: list[str]
    expect: str  # address that must come back
    contains: bool
    index: int = 0  # which output holds it (`field:`)


@dataclass
class Status:
    status: str
    why: list[str] = field(default_factory=list)


def _parse_source(s: str, where: str) -> tuple[str, str]:
    kind, _, detail = str(s).partition(":")
    kind = kind.strip()
    if kind not in SOURCE_KINDS or not detail.strip():
        raise RegistryError(f"{where}: source {s!r} must be '<kind>: <detail>' with kind one of "
                            f"{sorted(SOURCE_KINDS)}")
    return kind, detail.strip()


class Registry:
    def __init__(self, catalog: Catalog, records: list[Record], errors: list[str]):
        self.catalog = catalog
        self.records = records
        self.errors = errors
        self.by_key: dict[str, list[Record]] = {}
        for r in records:
            self.by_key.setdefault(r.key, []).append(r)
        self.by_ref = {r.ref: r for r in records}
        self._actions: dict[str, set[str]] | None = None

    # ------------------------------------------------------------------ load
    @classmethod
    def from_catalog(cls, catalog: Catalog) -> "Registry":
        records, errors = [], []
        self_root = catalog.directory  # sources name the card file from the catalog root
        for proto, card in catalog.cards.items():
            card_chain = int(card.raw.get("chain_id") or 1)
            for name, c in card.contracts.items():
                c = c or {}
                src = card.source_file(name)
                root = self_root or src.parent
                rel = src.relative_to(root).as_posix() if src.is_relative_to(root) else src.name
                implicit = ("card", f"catalog/{rel}")
                if "ref" in c:
                    continue
                where = f"{proto}.{name}"
                try:
                    addr = catalog.resolve_contract(name, proto)
                except CardError as e:
                    errors.append(str(e))
                    continue
                if not addr:  # TODO, $book.*, read-time: not a registry record (yet)
                    continue
                cat = c.get("category")
                if cat is None:
                    errors.append(f"{where}: no `category` (one of {sorted(CATEGORIES)})")
                elif cat not in CATEGORIES:
                    errors.append(f"{where}: category {cat!r} is not one of {sorted(CATEGORIES)}")
                sources = [implicit]
                for s in c.get("sources") or []:
                    try:
                        sources.append(_parse_source(s, where))
                    except RegistryError as e:
                        errors.append(str(e))
                st = c.get("status")
                if st is not None and st not in ("conflict", "retired"):
                    errors.append(f"{where}: `status` may only be set to conflict or retired (the rest is computed)")
                edges = c.get("edges") or {}
                for k in edges:
                    if k not in EDGE_KEYS:
                        errors.append(f"{where}: edge {k!r} is not one of {sorted(EDGE_KEYS)}")
                records.append(Record(int(c.get("chain_id") or card_chain), addr, proto, name, cat, c.get("kind"),
                                      [str(a) for a in c.get("aliases") or []], sources,
                                      list(c.get("proofs") or []), edges, st, str(c.get("note") or ""),
                                      bool(c.get("eoa")), c.get("name")))
        reg = cls(catalog, records, errors)
        for r in records:
            for k, refs in r.edges.items():
                for ref in refs if isinstance(refs, list) else [refs]:
                    if reg.resolve(ref, r) is None:
                        errors.append(f"{r.ref}: edge {k} -> {ref!r} does not resolve to a registry record")
            try:
                reg.proofs_of(r)
            except RegistryError as e:
                errors.append(str(e))
        return reg

    def resolve(self, ref: str, rec: Record) -> Record | None:
        """A contract ref (`name`, `card.name`, `$self`) seen from `rec`, as a registry record."""
        if ref == SELF:
            return rec
        try:
            a = self.catalog.resolve_contract(str(ref), rec.protocol)
        except CardError:
            return None
        if not a:
            return None
        proto, name = str(ref).split(".", 1) if "." in str(ref) else (rec.protocol, str(ref))
        meta = self.catalog.cards[proto].contracts.get(name) or {}
        while "ref" in meta:  # follow card-to-card refs to the owning record
            proto, name = meta["ref"].split(".", 1) if "." in meta["ref"] else (proto, meta["ref"])
            meta = self.catalog.cards[proto].contracts.get(name) or {}
        return self.by_ref.get(f"{proto}.{name}")

    # ---------------------------------------------------------------- proofs
    def proofs_of(self, rec: Record) -> list[Proof]:
        out = []
        for i, p in enumerate(rec.proofs):
            where = f"{rec.ref}.proofs[{i}]"
            if not isinstance(p, dict) or "read" not in p or "expect" not in p:
                raise RegistryError(f"{where}: a proof needs `read` and `expect`")
            src = self.resolve(p.get("from", SELF), rec)
            if src is None:
                raise RegistryError(f"{where}: `from: {p.get('from')}` is not a registry record")
            if src.chain_id != rec.chain_id:
                raise RegistryError(f"{where}: `from` is on chain {src.chain_id}, the record on {rec.chain_id}")
            try:
                sig = parse_signature(p["read"])
            except CardError as e:
                raise RegistryError(f"{where}: {e}") from e
            outs = [o.type for o in sig.outputs]
            exp, contains = p["expect"], False
            if isinstance(exp, dict):
                if set(exp) != {"contains"}:
                    raise RegistryError(f"{where}: expect must be a ref or {{contains: ref}}")
                exp, contains = exp["contains"], True
            index, pick = 0, p.get("field")
            if pick is not None:
                names = [o.name for o in sig.outputs]
                if contains or pick not in names or outs[names.index(pick)] != "address":
                    raise RegistryError(f"{where}: `field: {pick}` must name an address output of `read`")
                index = names.index(pick)
            elif outs != (["address[]"] if contains else ["address"]):
                raise RegistryError(f"{where}: `read` must return {'(address[])' if contains else '(address)'}")
            want = self.resolve(exp, rec)
            if want is None:
                raise RegistryError(f"{where}: expect {exp!r} is not a registry record")
            args = []
            for a, prm in zip(p.get("args") or [], sig.params):
                if prm.type == "address":
                    r2 = self.resolve(a, rec) if not is_address(str(a)) else None
                    args.append(r2.address if r2 else to_checksum_address(str(a)))
                elif prm.type == "string":
                    args.append(str(a))
                else:
                    args.append(int(a) if not isinstance(a, str) else int(a, 0))
            if len(args) != len(sig.params):
                raise RegistryError(f"{where}: {len(sig.params)} args expected")
            arg_txt = ",".join(str(a) for a in p.get("args") or [])
            got = f"{sig.name}({arg_txt})" + (f".{pick}" if pick is not None else "")
            out.append(Proof(f"{p.get('from', SELF)}.{got} {'contains' if contains else '=='} {exp}",
                             src.address, sig.canonical, args, outs, want.address, contains, index))
        return out

    def _proofs_or_none(self, rec: Record) -> list[Proof]:
        """Proofs whose spec resolves; a broken spec is already in `self.errors`."""
        try:
            return self.proofs_of(rec)
        except RegistryError:
            return []

    # ---------------------------------------------------------------- status
    def status(self, rec: Record, results: dict) -> Status:
        if rec.status_set == "retired":
            return Status("retired", ["marked retired in the card"])
        why = []
        if rec.status_set == "conflict":
            why.append("marked conflict in the card")
        others = [o.ref for o in self.by_key.get(rec.key, []) if o.protocol != rec.protocol]
        if others:
            why.append(f"also claimed by {', '.join(others)}")
        res = results.get(rec.key) or {}
        if res.get("code") is False and not rec.eoa:
            why.append(f"no contract code at this address on chain {rec.chain_id}")
        elif res.get("code") is True and rec.eoa:
            why.append(f"marked eoa but has contract code on chain {rec.chain_id}")
        proofs = self._proofs_or_none(rec)
        ran = {p["id"]: p for p in res.get("proofs") or []}
        for p in proofs:
            r = ran.get(p.id)
            if r is not None and r.get("ok") is False:
                why.append(f"proof failed: {p.id} (got {r.get('got')})")
        if why:
            return Status("conflict", why)
        kinds = sorted({k for k, _ in rec.sources})
        passed = [p.id for p in proofs if (ran.get(p.id) or {}).get("ok") is True]
        if len(kinds) >= 2:
            return Status("verified", [f"independent sources: {', '.join(kinds)}"])
        if kinds and passed:
            return Status("verified", [f"source {kinds[0]} + onchain proof: {passed[0]}"])
        missing = "no onchain proof has passed" if proofs else "no onchain proof declared"
        if proofs and not ran:
            missing = "proofs not run yet (defios registry verify)"
        return Status("unverified", [f"one source ({', '.join(kinds) or 'none'}); {missing}"])

    # ---------------------------------------------------------------- export
    def edges(self) -> list[dict]:
        out = []
        for r in self.records:
            for k, refs in r.edges.items():
                rel, direction = EDGE_KEYS.get(k, (None, None))
                if rel is None:
                    continue
                for ref in refs if isinstance(refs, list) else [refs]:
                    o = self.resolve(ref, r)
                    if o is None:
                        continue
                    a, b = (o, r) if direction == "in" else (r, o)
                    out.append({"from": a.key, "relation": rel, "to": b.key, "from_ref": a.ref, "to_ref": b.ref})
        return sorted(out, key=lambda e: (e["from"], e["relation"], e["to"]))

    def actions_touching(self, rec: Record) -> list[str]:
        if self._actions is None:
            self._actions = {}
            for (addr, _sel), uses in self.catalog.known_functions().items():
                for u in uses:
                    if u.get("action"):
                        self._actions.setdefault(addr, set()).add(f"{u['protocol']}.{u['action']}")
        return sorted(self._actions.get(rec.address.lower(), ()))

    def describe(self, rec: Record, results: dict) -> dict:
        st = self.status(rec, results)
        res = results.get(rec.key) or {}
        card = self.catalog.cards[rec.protocol].raw
        d = {
            "chain_id": rec.chain_id, "address": rec.address, "protocol": rec.protocol,
            "protocol_name": card.get("name"), "name": rec.name, "title": rec.title, "ref": rec.ref,
            "category": rec.category, "kind": rec.kind, "eoa": rec.eoa, "aliases": rec.aliases,
            "status": st.status, "why": st.why,
            "card_reviewed": bool(card.get("reviewed")),
            "sources": [f"{k}: {v}" for k, v in rec.sources],
            "proofs": [{"id": p.id, "ok": (({q["id"]: q for q in res.get("proofs") or []}.get(p.id)) or {}).get("ok")}
                       for p in self._proofs_or_none(rec)],
            "proxy": {k: res[k] for k in ("implementation", "admin", "beacon") if res.get(k)},
            "onchain": {k: res[k] for k in ("name", "symbol") if res.get(k)},
            "actions": self.actions_touching(rec),
        }
        if rec.note:
            d["note"] = rec.note
        return d

    def export_index(self, results: dict) -> dict:
        meta = results.get("_meta") or {}
        protocols = {}
        for proto, card in sorted(self.catalog.cards.items()):
            protocols[proto] = {"name": card.raw.get("name"), "status": card.raw.get("status"),
                                "reviewed": bool(card.raw.get("reviewed")),
                                "chains": sorted({r.chain_id for r in self.records if r.protocol == proto}),
                                "actions": sorted(card.actions)}
        deployments = {}
        for r in sorted(self.records, key=lambda r: (r.chain_id, r.address.lower(), r.protocol)):
            d = self.describe(r, results)
            d.pop("actions")
            deployments.setdefault(r.key, []).append(d)
        return {"schema": SCHEMA, "proofs_checked": meta, "protocols": protocols,
                "deployments": deployments, "edges": self.edges()}

    def actions_md(self) -> str:
        """catalog/ACTIONS.md: every card action on one page, for agents that grep before they load a card."""
        def short(ref):
            return str(ref).split(".")[-1]

        def free_vars(spec, acc):
            if isinstance(spec, str) and spec.startswith("$") and not spec.startswith("$book."):
                if spec[1:] not in ("AVATAR", "amount", "shares", "token"):
                    acc.add(spec[1:])
            elif isinstance(spec, dict):
                for v in spec.values():
                    free_vars(v, acc)
            elif isinstance(spec, list):
                for v in spec:
                    free_vars(v, acc)
            return acc

        out = ["# Actions (generated by `defios registry export`; do not edit)", "",
               "One section per card. Plan one with `defios plan <card>.<action>=<amount> [--token T]`:",
               "`input` is what the amount is in, `--token` picks one entry of `tokens`,",
               "each `--param` name must be given as `--param name=value`.",
               "Ethereum first, then the other chains by TVL (`<card>_<chain>`, e.g. `aave_v3_arbitrum`). A vault only",
               "sees the cards of its own chain. Where each card lives: `catalog/README.md`.", ""]
        for proto, card in sorted(self.catalog.cards.items(),
                                  key=lambda kv: (chain_rank(int(kv[1].raw.get("chain_id") or 1)), kv[0])):
            if not card.actions:
                continue
            cid = int(card.raw.get("chain_id") or 1)
            out += [f"## {proto}: {card.raw.get('name')} (chain {CHAIN_NAMES.get(cid, cid)})", "",
                    "| action | input | tokens | --param | does |",
                    "|---|---|---|---|---|"]
            for name, a in card.actions.items():
                toks = ", ".join(short(t) for t in a.get("tokens") or [])
                summary = str(a.get("summary") or "").replace("|", "/")
                params = set()
                for c in a.get("calls") or []:
                    free_vars(c.get("args"), params)
                lk = card.raw.get("lookups") or {}
                params = {lk[v.split(".")[0]].get("param", v) if v.split(".")[0] in lk else v for v in params}
                params = ", ".join(sorted(params - set(a.get("defaults") or {})))
                inp = short(a["input"]) if a.get("input") else (f"the {a['token_from'].split('.')[-1]}"
                                                               if a.get("token_from") else "")
                out.append(f"| `{name}` | {inp} | {toks} | {params} | {summary} |")
            out.append("")
        return "\n".join(out)

    def catalog_md(self) -> str:
        """catalog/README.md: protocol -> version -> chain -> card id and folder (Ethereum first, then by TVL)."""
        root = self.catalog.directory
        rows: dict[str, list] = {}
        for proto, card in self.catalog.cards.items():
            rel = card.path.parent.relative_to(root) if root else card.path.parent
            parts = rel.parts
            cid = int(card.raw.get("chain_id") or 1)
            chain = CHAIN_NAMES.get(cid, str(cid))
            i = parts.index(chain) if chain in parts else len(parts) - 1
            group, version, market = parts[0], "/".join(parts[1:i]), "/".join(parts[i + 1:])
            rows.setdefault(group, []).append((version, chain_rank(cid), market, chain, proto, rel.as_posix(),
                                               card.raw.get("status") == "reviewed", len(card.actions)))
        out = ["# Catalog (generated by `defios registry export`; do not edit)", "",
               "Folders are `<protocol>/[<version or product>/]<chain>/[<market>/]`, Ethereum first, then chains by",
               "DeFi TVL. Each folder holds one card (`card.yaml`, optional `registry.yaml` and `NOTES.md`). Cards are",
               "named by their `protocol:` field (the id in the table); every reference uses that id, never the folder.",
               "", f"{len(self.catalog.cards)} cards on {len({r[3] for v in rows.values() for r in v})} chains. "
               "Chains: " + ", ".join(f"{CHAIN_NAMES[c]} ({c})" for c in CHAIN_ORDER) + ".", ""]
        for group in sorted(rows):
            out += [f"## {group}", "", "| version | chain | market | card id | reviewed | actions | folder |",
                    "|---|---|---|---|---|---|---|"]
            for version, _, market, chain, proto, rel, rev, n in sorted(rows[group]):
                out.append(f"| {version or '-'} | {chain} | {market or '-'} | `{proto}` | {'yes' if rev else 'draft'} "
                           f"| {n} | [`{rel}/`]({rel}/card.yaml) |")
            out.append("")
        return "\n".join(out)

    def tokens_md(self, results: dict) -> str:
        """catalog/TOKENS.md: every ERC-20 the catalog knows (a record with `decimals`), verified ones first."""
        rows: dict[str, list[str]] = {"verified": [], "other": []}
        for r in sorted(self.records, key=lambda r: (chain_rank(r.chain_id), r.name.lower(), r.protocol)):
            meta = self.catalog.contract_meta(r.protocol, r.name)
            if meta.get("decimals") is None:
                continue
            st = self.status(r, results).status
            under = r.edges.get("underlying")
            under = ", ".join(under) if isinstance(under, list) else (under or "")
            title = str(r.title or "").replace("|", "/")
            rows["verified" if st == "verified" else "other"].append(
                f"| {r.name} | {CHAIN_NAMES.get(r.chain_id, r.chain_id)} | {title} | `{r.address}` | {meta['decimals']} "
                f"| {r.protocol} | {r.category or ''} "
                f"| {r.kind or ''} | {under} |" + ("" if st == "verified" else f" {st} |"))
        head = "| symbol | chain | name | address | decimals | card | category | kind | underlying |"
        sep = "|---|---|---|---|---|---|---|---|---|"
        out = ["# Tokens (generated by `defios registry export`; do not edit)", "",
               "Every ERC-20 in the catalog: tokens, receipt tokens and vault shares. Use the `symbol` as",
               "`--token` (or `<card>.<symbol>` when two cards share one). Read amounts with `decimals`.",
               "How to work with them: `skills/defios-tokens/SKILL.md`.", "",
               f"## Verified ({len(rows['verified'])}): an agent may act on these", "", head, sep,
               *rows["verified"], "",
               f"## Not verified ({len(rows['other'])}): shown for reading, never acted on", "",
               head + " status |", sep + "---|", *rows["other"], ""]
        return "\n".join(out)

    # ---------------------------------------------------------------- whois
    def whois(self, address: str, chain_id: int | None, results: dict) -> dict:
        if not is_address(address):
            raise RegistryError(f"{address!r} is not an address")
        a = address.lower()
        hits = [r for r in self.records if r.address.lower() == a and (chain_id is None or r.chain_id == chain_id)]
        out: dict[str, Any] = {"address": to_checksum_address(address), "chain_id": chain_id,
                               "matches": [self.describe(r, results) for r in hits]}
        keys = {r.key for r in hits}
        out["edges"] = [e for e in self.edges() if e["from"] in keys or e["to"] in keys]
        if not hits:
            out["verdict"] = "unknown: not in the registry. Do not act on it; say so."
        else:
            sts = {m["status"] for m in out["matches"]}
            out["verdict"] = ("verified" if sts == {"verified"} else
                              "conflict: a human must resolve it" if "conflict" in sts else
                              "retired" if sts == {"retired"} else "unverified: shown, never acted on")
        return out


# --------------------------------------------------------------------------- #
# Running the proofs
# --------------------------------------------------------------------------- #


def _word_to_addr(b: bytes) -> str | None:
    if len(b) < 32 or not any(b[12:32]):
        return None
    return to_checksum_address("0x" + b[12:32].hex())


def _read_text(rpc, address: str, fn: str, block: int) -> str | None:
    """ERC-20 name() / symbol(): a string, or a bytes32 for old tokens (MKR-style); None if absent."""
    try:
        raw = rpc.call_raw(address, keccak(text=f"{fn}()")[:4], block=block)
    except ChainError:
        return None
    try:
        v = abi_decode(["string"], raw)[0]
    except Exception:
        v = raw[:32].rstrip(b"\0").decode("utf-8", "ignore") if len(raw) == 32 else ""
    v = v.strip().replace("\0", "")
    return v[:64] or None


def symbol_mismatches(reg: Registry, results: dict) -> list[str]:
    """Token-like records whose onchain symbol() is neither their key nor one of their aliases."""
    out = []
    for r in reg.records:
        sym = (results.get(r.key) or {}).get("symbol")
        if not sym or r.category not in TOKEN_LIKE:
            continue
        names = {r.name.lower()} | {a.lower() for a in r.aliases}
        if sym.lower() not in names:
            out.append(f"{r.ref}: onchain symbol() is {sym!r}; use it as the key or add it to aliases")
    return out


def verify(reg: Registry, rpcs: dict[int, Any], chains: list[int] | None = None) -> dict:
    """Run code checks, EIP-1967 reads and every proof on the given chains. Returns the
    results map (record key -> result) with `_meta` = {chain: {block, checked}}."""
    results: dict[str, Any] = {"_meta": {}}
    for chain_id in sorted({r.chain_id for r in reg.records}):
        if chains and chain_id not in chains:
            continue
        rpc = rpcs.get(chain_id)
        if rpc is None:
            continue
        got_chain = rpc.chain_id()
        if got_chain != chain_id:
            raise ChainError(f"RPC for chain {chain_id} answers chain {got_chain}")
        block = rpc.block_number()
        results["_meta"][str(chain_id)] = {"block": block, "checked": date.today().isoformat()}
        for rec in reg.records:
            if rec.chain_id != chain_id or rec.key in results:
                continue
            res: dict[str, Any] = {"code": len(rpc.get_code(rec.address, block)) > 0, "proofs": []}
            for name, slot in EIP1967.items():
                a = _word_to_addr(rpc.get_storage_at(rec.address, slot, block))
                if a:
                    res[name] = a
            if res["code"]:
                for fn in ("name", "symbol"):
                    v = _read_text(rpc, rec.address, fn, block)
                    if v:
                        res[fn] = v
            for p in reg.proofs_of(rec):
                pr: dict[str, Any] = {"id": p.id}
                try:
                    sig = parse_signature(p.sig)
                    data = bytes.fromhex(sig.selector[2:]) + abi_encode([q.type for q in sig.params], p.args)
                    raw = rpc.call_raw(p.target, data, block=block)
                    val = abi_decode(p.out_types, raw)[p.index]
                    if p.contains:
                        pr["ok"] = p.expect.lower() in {str(v).lower() for v in val}
                        pr["got"] = f"{len(val)} addresses"
                    else:
                        pr["ok"] = str(val).lower() == p.expect.lower()
                        pr["got"] = to_checksum_address(val)
                except ChainError as e:
                    pr["ok"], pr["got"] = False, f"reverted: {str(e)[:80]}"
                except Exception as e:  # undecodable return: the contract is not what we think
                    pr["ok"], pr["got"] = False, f"bad return: {str(e)[:80]}"
                res["proofs"].append(pr)
            results[rec.key] = res
    return results


def load_results(catalog_dir: Path) -> dict:
    p = Path(catalog_dir) / PROOFS_FILE
    return json.loads(p.read_text()) if p.exists() else {"_meta": {}}


def merge_results(old: dict, new: dict) -> dict:
    """Keep results for chains that were not re-checked; drop records that no longer exist."""
    out = {k: v for k, v in old.items() if k != "_meta" and k.split(":")[0] not in new.get("_meta", {})}
    out.update({k: v for k, v in new.items() if k != "_meta"})
    meta = {**(old.get("_meta") or {}), **(new.get("_meta") or {})}
    return {"_meta": dict(sorted(meta.items())), **dict(sorted(out.items()))}


def dump(data: dict) -> str:
    return json.dumps(data, indent=1, sort_keys=False) + "\n"


def summarize_whois(res: dict) -> str:
    if not res["matches"]:
        return f"{res['address']}: {res['verdict']}"
    lines = []
    for m in res["matches"]:
        onc = m.get("onchain") or {}
        tag = f" [{onc.get('symbol')}{' · ' + onc['name'] if onc.get('name') else ''}]" if onc.get("symbol") else ""
        lines.append(f"{m['address']} on chain {m['chain_id']}: {m['protocol_name']} / {m['name']}{tag} "
                     f"({m['category']}) — {m['status'].upper()}")
        for w in m["why"]:
            lines.append(f"  · {w}")
        if m["proxy"]:
            lines.append("  proxy: " + ", ".join(f"{k} {v}" for k, v in m["proxy"].items()))
        if m["actions"]:
            lines.append("  card actions that call it: " + ", ".join(m["actions"]))
        if not m["card_reviewed"]:
            lines.append("  card is a draft (reviewed: false)")
    for e in res["edges"]:
        lines.append(f"  edge: {e['from_ref']} {e['relation']} {e['to_ref']}")
    lines.append(f"verdict: {res['verdict']}")
    return "\n".join(lines)


def summarize_verify(reg: Registry, results: dict, checked: list[str]) -> str:
    counts: dict[str, int] = {}
    bad = []
    for r in reg.records:
        st = reg.status(r, results)
        counts[st.status] = counts.get(st.status, 0) + 1
        if st.status == "conflict":
            bad.append(f"  CONFLICT {r.ref} ({r.address}, chain {r.chain_id}): {'; '.join(st.why)}")
    meta = results.get("_meta") or {}
    head = ", ".join(f"chain {c} @ block {meta[c]['block']}" for c in checked if c in meta) or "no chain checked"
    tally = ", ".join(f"{counts.get(s, 0)} {s}" for s in STATUSES)
    warn = [f"  symbol: {w}" for w in symbol_mismatches(reg, results)]
    return "\n".join([f"registry verify: {head}", f"  {len(reg.records)} records: {tally}", *bad, *warn])
