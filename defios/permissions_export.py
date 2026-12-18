"""catalog/permissions.json: every card action as Zodiac Roles v2 permissions, for agents that read instead of run.

Written by `defios registry export` from the same code `defios permit` and `check` use, so the file can't drift from
what the engine enforces. Avatar-agnostic: Vault-pinned params use EqualToAvatar, so the JSON fits any Safe.

Per call:
    target       {ref, address} or {ref, per_token: true} (one permission per token in `tokens`)
    signature    canonical; selector
    send / delegatecall
    params       one entry per top-level parameter: how the card scopes it and what kind of parameter it is
                 (`class`, explained in catalog/SCOPING.md), plus the card's `scoping:` note when it has one
    condition    the Roles condition in zodiac-roles-sdk shape {paramType, operator, compValue, children},
                 or null when the function is allowed with no condition; `needs` when it must be pinned per instance
"""
from __future__ import annotations

import re
from typing import Any

from eth_utils import to_checksum_address

from .catalog import AVATAR, TOKEN, Catalog, CardError, parse_signature, receiver_like
from .permit import ConditionBuilder, PermitError
from .roles.conditions import AbiType, Condition, Operator, describe_comp_value

SCHEMA = "defios.permissions/1"
SENTINEL = "0x00000000000000000000000000000000A11A7A12"  # stands for the avatar while building
SENTINEL_WORD = bytes(12) + bytes.fromhex(SENTINEL[2:])

PARAM_TYPE = {AbiType.NONE: "None", AbiType.STATIC: "Static", AbiType.DYNAMIC: "Dynamic", AbiType.TUPLE: "Tuple",
              AbiType.ARRAY: "Array", AbiType.CALLDATA: "Calldata", AbiType.ABI_ENCODED: "AbiEncoded"}
OPERATOR = {Operator.PASS: "Pass", Operator.AND: "And", Operator.OR: "Or", Operator.NOR: "Nor",
            Operator.MATCHES: "Matches", Operator.ARRAY_SOME: "ArraySome", Operator.ARRAY_EVERY: "ArrayEvery",
            Operator.ARRAY_SUBSET: "ArraySubset", Operator.EQUAL_TO_AVATAR: "EqualToAvatar",
            Operator.EQUAL_TO: "EqualTo", Operator.GREATER_THAN: "GreaterThan", Operator.LESS_THAN: "LessThan",
            Operator.SIGNED_INT_GREATER_THAN: "SignedIntGreaterThan",
            Operator.SIGNED_INT_LESS_THAN: "SignedIntLessThan", Operator.BITMASK: "Bitmask",
            Operator.CUSTOM: "Custom", Operator.WITHIN_ALLOWANCE: "WithinAllowance",
            Operator.ETHER_WITHIN_ALLOWANCE: "EtherWithinAllowance",
            Operator.CALL_WITHIN_ALLOWANCE: "CallWithinAllowance"}

# Parameter classes (catalog/SCOPING.md has one section per class). First match on the name wins.
CLASSES = [
    ("mode", r"TokenBalance$|^kind$|^partiallyFillable$|^appData$|^stake$"),
    ("market", r"^(oracle|irm|lltv)$"),
    ("calls", r"Fills$|^optData$"),
    ("min_out", r"^_?(min|minimum)|^amountOutMin|^buyAmount$|^limit|^min_|^max\w*In$"),
    ("deadline", r"deadline|^validTo$|^validDuration$|^expiry$|^timestamp$|^creationTime$|Maturity|^day$"),
    ("fee", r"fee"),
    ("referral", r"referr|^originCode$"),
    ("calls", r"^(calls|data|callData|hookData|extraData|_data|params|options|proofs|_hints|hop)$"),
    ("spender", r"^(spender|operator|authorized|_spender)$"),
    ("delegate", r"^(delegatee|delegate|destinationCaller)$"),
    ("chain", r"destinationDomain|dstEid|chainId|domain"),
    ("market", r"market|pool|vault|^_pid$|^reserveId$|lender|rewarder|gauge|comet|creditAccount"),
    ("asset", r"^_?(asset|token|tokenIn|tokenOut|sellToken|buyToken|reward|underlying|collateral|coin)s?_?$"
              r"|token|^YT$|^depositAsset$|^assetOut$|^assetAddr$"),
    ("index", r"^(i|j|_i|_j|index|tokenIndex|owner_index)$"),
    ("id", r"id$|Id$|^_?id|Ids$|^request$|ticket|queueIndex|^year$|^month$|^nonce$"),
    ("position_setting", r"interest_rate|^lt$|^discount$|^tick"),
    ("mode", r"mode|category|useAs|usingAs|^is|^_?use|^claim$|^_stake$|^_claim|^unwrap$|^should|^burnFrom|^_lock$"),
    ("amount", r"amount|amt$|^liquidity$|^assets_?$|^shares_?$|^wad$|^dx$|^_?value$|^net|^exact|^_burn|^qty"),
]


def param_class(name: str, spec: Any) -> str:
    if spec == AVATAR or (isinstance(spec, dict) and spec.get("one_of") == [AVATAR]):
        return "recipient"
    for cls, rx in CLASSES:
        if re.search(rx, name, re.I):
            return cls
    return "other"


def _json(c: Condition) -> dict:
    if c.operator == Operator.EQUAL_TO and c.comp_value == SENTINEL_WORD:
        return {"paramType": "Static", "operator": "EqualToAvatar"}
    d: dict[str, Any] = {"paramType": PARAM_TYPE[c.param_type], "operator": OPERATOR[c.operator]}
    if c.comp_value:
        d["compValue"] = "0x" + c.comp_value.hex()
        v = describe_comp_value(c)
        if v is not None:
            d["value"] = v
    if c.children:
        d["children"] = [_json(k) for k in c.children]
    return d


def _scope(spec: Any, p, catalog: Catalog, proto: str) -> dict:
    """How the card scopes one parameter, in words an agent can act on."""
    if spec is None:
        return {"scope": "free"}
    if spec == AVATAR:
        return {"scope": "avatar"}
    if spec == TOKEN:
        return {"scope": "whitelist", "of": "the action's tokens"}
    if isinstance(spec, dict) and "one_of" in spec:
        return {"scope": "whitelist", "of": spec["one_of"]}
    if isinstance(spec, (dict, list)):
        return {"scope": "per_field"}
    if isinstance(spec, (bool, int)):
        return {"scope": "fixed", "value": spec}
    if isinstance(spec, str) and spec.startswith("$book."):
        return {"scope": "fixed", "value": spec, "set_by": "the operator (book_vars)"}
    if isinstance(spec, str) and spec.startswith("$"):
        lk = (catalog.cards[proto].raw.get("lookups") or {}).get(spec[1:].split(".", 1)[0])
        if lk:
            return {"scope": "pin_per_instance", "lookup": spec[1:].split(".", 1)[0], "param": lk.get("param")}
        return {"scope": "free", "variable": spec[1:]}
    if isinstance(spec, str) and catalog.is_contract_ref(spec, proto):
        try:
            a = catalog.resolve_contract(spec, proto, {})
        except CardError:
            a = None
        return {"scope": "fixed", "ref": spec, "value": to_checksum_address(a) if a else None}
    return {"scope": "fixed", "value": spec}


def _describe(p, spec, catalog: Catalog, proto: str, notes: dict, path: str) -> dict:
    d = {"name": p.name, "type": p.type, "class": param_class(p.name, spec), **_scope(spec, p, catalog, proto)}
    if p.is_tuple and not p.is_array:
        d["class"] = "struct"
        sub = spec if isinstance(spec, dict) else {}
        d["fields"] = [_describe(c, sub.get(c.name), catalog, proto, notes, f"{path}.{c.name}") for c in p.components]
    if receiver_like(p) and d["scope"] != "avatar":
        d["class"] = "recipient"
        if d["scope"] == "fixed" and d.get("ref"):
            d["note_receiver"] = "pinned to a protocol contract by design, not the avatar"
        else:
            d["warning"] = "receiver-like parameter not pinned to the avatar"
    if path in notes:
        d["note"] = notes[path]
    return d


def _target(catalog: Catalog, proto: str, ref: str) -> dict:
    if ref == TOKEN:
        return {"ref": TOKEN, "per_token": True}
    if ref.startswith("$book."):
        return {"ref": ref, "address": None, "set_by": "the operator (book_vars)"}
    if ref.startswith("$"):
        return {"ref": ref, "address": None, "pin_per_instance": ref[1:]}
    try:
        a = catalog.resolve_contract(ref, proto, {})
    except CardError:
        a = None
    return {"ref": ref, "address": to_checksum_address(a) if a else None}


def export_permissions(catalog: Catalog) -> dict:
    builder = ConditionBuilder(catalog, SENTINEL)
    out: dict[str, Any] = {}
    for proto in sorted(catalog.cards):
        card = catalog.cards[proto]
        acts: dict[str, Any] = {}
        for aname in sorted(card.actions):
            action = card.actions[aname]
            try:
                tokens = catalog.action_tokens(proto, action, {})
            except CardError:
                tokens = []
            entry: dict[str, Any] = {"summary": action.get("summary")}
            if action.get("tokens"):
                entry["tokens"] = {sym: addr for sym, addr in zip(action["tokens"], tokens)} \
                    if len(tokens) == len(action["tokens"]) else action["tokens"]
            calls = []
            for i, call in enumerate(action.get("calls") or []):
                if "sig" not in call:
                    calls.append({"not_a_call": {k: call[k] for k in call if k in ("external", "sign", "signer")},
                                  "note": "needs an off-chain signature or a step outside the role: not permissionable"})
                    continue
                sig = parse_signature(call["sig"])
                args = call.get("args") or {}
                notes = call.get("scoping") or {}
                params = []
                for p in sig.params:
                    params.append(_describe(p, args.get(p.name), catalog, proto, notes, p.name))
                c: dict[str, Any] = {"target": _target(catalog, proto, call["target"]), "signature": sig.canonical,
                                     "selector": sig.selector, "send": bool(call.get("send")),
                                     "delegatecall": call.get("operation") == "delegatecall", "params": params}
                if call.get("note"):
                    c["note"] = call["note"]
                try:
                    root, _ = builder.call(proto, aname, i, call, tokens)
                    c["condition"] = _json(root) if root else None
                except PermitError as e:
                    c["condition"] = None
                    c["needs"] = str(e).split(": ", 1)[-1]
                calls.append(c)
            entry["calls"] = calls
            acts[aname] = entry
        out[proto] = {"name": card.raw.get("name"), "chain_id": card.raw.get("chain_id"),
                      "status": card.raw.get("status"), "reviewed": bool(card.raw.get("reviewed")), "actions": acts}
    return {"schema": SCHEMA,
            "generated_by": "defios registry export (do not edit; edit the cards)",
            "avatar": "EqualToAvatar = the Safe the Roles modifier acts for; no address is baked in",
            "classes": "catalog/SCOPING.md explains every `class` and how to scope it",
            "protocols": out}
