---
name: defios-permissions
description: Build Zodiac Roles permissions for a Safe from the DeFi_os database, by reading files, without running code. Use when asked to whitelist, allow or scope DeFi actions for an agent or a role ("let the role supply USDC and borrow WETH on Aave", "allow swapping these 5 tokens for those 3 on CoW", "what do I need to permit to use Pendle?"), to explain what a protocol function's parameters do and which to pin, or to review a permissions payload against the database.
---

# Build Roles permissions from the database

DeFi_os is a database of DeFi protocols for agents that operate a Safe through a Zodiac Roles modifier: which
contracts, which exact functions each action calls, and how every parameter should be scoped. With this skill you turn
a request into a **Zodiac Roles permissions JSON** by reading files. Nothing to install, nothing to run.

(If your environment can run Python, the optional `defios` engine does the same against the live role and simulates it:
see `skills/defios`. This skill doesn't need it.)

## The files

| File | Use it for |
|---|---|
| `catalog/ACTIONS.md` | Find the protocol and action: one table per protocol, every action, its tokens, what it does |
| `catalog/permissions.json` | **The source for building.** Per protocol → action → calls: target, signature, selector, execution options, every parameter with its `class` and scope, and the ready Roles `condition` |
| `catalog/SCOPING.md` | What each parameter `class` means, the recommended scope, the risk if you leave it free |
| `catalog/TOKENS.md` | Token symbol → verified address and decimals |
| `catalog/index.json` | Every deployment: verification status, proofs, proxy implementation |
| `catalog/<protocol>/[<version>/]<chain>/card.yaml` (+ `NOTES.md`) | The facts behind it all: sources, UI routes to avoid, `not_needed` permissions, notes |

## Procedure

1. **Pin down the request.** For each thing the human wants: protocol, action, tokens (or market/vault), chain.
   Ask about anything ambiguous in one message (which market? which chain?). Every card holds one chain: mainnet
   cards have plain names (`aave_v3`), the others end in the chain (`aave_v3_arbitrum`, `tokens_base`). Use only
   cards whose `chain_id` is the Safe's chain; the same symbol has another address on every chain.
2. **Find it.** Search `catalog/ACTIONS.md` (and the `aliases` in `card.yaml` files) for the protocol and action.
   **Not in the database → say "not covered by DeFi_os: <what>" and stop.** Never take an address, a signature or a
   selector from memory, a block explorer or a UI.
3. **Check trust.** In `permissions.json`, the protocol's `reviewed`: a `false` card is a draft, so tell the human.
   In `catalog/index.json`, each target's deployment `status` should be `verified`.
4. **Add the exits.** For every way in, include the way out: supply → withdraw, borrow → repay, stake → unstake/claim,
   swap order → cancel. A role that can enter but not exit is a trap in an emergency.
5. **Collect the calls.** For each action, take every entry of `protocols.<p>.actions.<a>.calls`:
   - `target.address`: the permission's `targetAddress`.
   - `target.per_token: true` (e.g. `approve`): one permission **per token** you're allowing, `targetAddress` = the
     token (addresses in the action's `tokens` map, or `TOKENS.md`).
   - `target.pin_per_instance` / a `needs` line: the card can't know the instance (a Morpho market, a Pendle market,
     a specific vault). Ask the human which one, and resolve its address from the card's `lookups` or the protocol
     skill (`skills/defios-morpho`, `skills/defios-pendle`). Don't guess.
   - `not_a_call`: needs an off-chain signature (RFQ mints/redeems). Roles can't scope it, so tell the human.
6. **Narrow the conditions.** Start from each call's `condition` and change only what the request needs:
   - A token whitelist (`Or` of `EqualTo`) lists every token the card supports: keep only the requested ones.
   - Parameters with `scope: free` and class `asset`, `market`, `chain`, `fee` (e.g. CoW `sellToken`/`buyToken`):
     follow `SCOPING.md`, normally an `Or` of the allowed values. Read each parameter's `note` first.
   - Never loosen a `recipient` (`EqualToAvatar`), a `spender`, or a `fixed` value without the human's explicit OK.
7. **Merge.** Roles keeps **one condition per (target, function)**. If two actions call the same function (Aave
   `supply` and `supply_other` both call `pool.supply`), make one permission whose whitelist is the union. If they
   differ in anything else, keep them as the tighter one and ask. Same for what the role **already** allows: applying
   your payload replaces the existing scope on those functions. If you can't read the live role, say so.
8. **Review against `SCOPING.md`** parameter by parameter. Every deviation from the recommendation goes in
   `deviations` with its risk in one line ("buyAmount free: Roles can't check the price; simulate every order").
9. **Write the payload** (format below) and a short summary for the human: what it allows, in plain words, the
   exits, the deviations, anything not covered.
10. **Hand off.** The Vault's owners apply it, because the Roles modifier is owned by the Vault: with the Zodiac Roles app
    or `zodiac-roles-sdk` (it turns permissions into the Roles transactions for the Vault to sign), or with the
    `defios permit` engine command, which merges against the live role and checks every call. Recommend simulating the
    resulting transaction before signing.

## Payload format

```json
{
  "description": "Aave v3 core: supply USDC, USDT, DAI, USDS, GHO; borrow WETH, WBTC; withdraw and repay",
  "chain_id": 1,
  "avatar": "EqualToAvatar = the Safe the Roles modifier acts for",
  "built_from": ["aave_v3.supply", "aave_v3.withdraw", "aave_v3.borrow_other", "aave_v3.repay_other"],
  "deviations": [],
  "permissions": [
    {
      "label": "supply USDC/USDT/DAI/USDS/GHO for the Vault",
      "targetAddress": "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2",
      "selector": "0x617ba037",
      "signature": "supply(address,uint256,address,uint16)",
      "condition": { "paramType": "Calldata", "operator": "Matches", "children": [ "…one node per parameter…" ] }
    }
  ]
}
```

Each permission is a `zodiac-roles-sdk` permission (`targetAddress`, `selector`, `condition`, optional `send` /
`delegatecall`) plus two readable fields, `label` and `signature`; drop them if your tool is strict.
Complete, correct examples: [`examples/aave-v3-supply-borrow.json`](examples/aave-v3-supply-borrow.json),
[`examples/cowswap-sell-buy-lists.json`](examples/cowswap-sell-buy-lists.json).

### Writing conditions by hand

- The root is `Calldata` / `Matches` with one child per parameter, in order. Trailing free parameters can be omitted;
  a free parameter in the middle is `Pass` with its type (`Static` for value types, `Dynamic` for `bytes`/`string`,
  `Tuple`/`Array` with children).
- `EqualTo` on a value type: `compValue` is the 32-byte ABI word, e.g. an address left-padded to 64 hex digits
  (`0x000000000000000000000000` + the address, lowercase). The `value` field in the database is the readable form.
- A whitelist: `{"paramType": "None", "operator": "Or", "children": [EqualTo, EqualTo, …]}`.
- The Safe itself: `{"paramType": "Static", "operator": "EqualToAvatar"}` (no `compValue`).
- A struct (`order`, `marketParams`): `{"paramType": "Tuple", "operator": "Matches", "children": [one per field]}`.
- `null` condition: the function is allowed with any arguments. Only where `permissions.json` says so.

The names are the `zodiac-roles-sdk` enum members. If a tool wants numbers: ParameterType None 0, Static 1,
Dynamic 2, Tuple 3, Array 4, Calldata 5, AbiEncoded 6. Operator Pass 0, And 1, Or 2, Nor 3, Matches 5, ArraySome 6,
ArrayEvery 7, ArraySubset 8, EqualToAvatar 15, EqualTo 16, GreaterThan 17, LessThan 18, SignedIntGreaterThan 19,
SignedIntLessThan 20, Bitmask 21, Custom 22, WithinAllowance 28, EtherWithinAllowance 29, CallWithinAllowance 30.

## Rules

- Addresses, signatures and selectors come from the database only. Not covered → say so.
- Recipients are the Safe (`EqualToAvatar`). Spenders are the protocol contract the card names. No exceptions without
  the human's written OK, recorded in `deviations`.
- `delegatecall: true` only where `permissions.json` has it (CoW's order signer). `send: true` only for native-ETH
  actions.
- Free calldata (`class: calls`) is arbitrary execution: don't allow it.
- Slippage (`min_out`) can't be enforced by Roles: say so whenever a swap or a min-out exit is in the payload.
- Optional hardening to offer: `WithinAllowance` caps on amounts (borrow size, daily swap volume).
