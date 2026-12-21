# Scoping guide: what each parameter is, and how tight to make it

Every parameter in `catalog/permissions.json` carries a `class`. This page says, per class, what the parameter does,
the **recommended scope**, and **what can go wrong if you leave it free**. The recommendations are the defaults the
cards use. You (or the human you work for) may choose otherwise: that is a legitimate decision, **at your own risk**.
When you deviate, say so in the payload summary, with the risk in one line (see `skills/defios-permissions`).

The threat model: the role will be used by an agent that can be wrong, confused, prompt-injected, or whose key leaks.
A good role makes the worst action it allows boring.

Roles v2 operators used below: `EqualTo`, `EqualToAvatar` (the Safe the role acts for, so no address is baked in),
`Or` (a whitelist), `Pass` (free), `Matches` (go into a struct or array), `GreaterThan`/`LessThan`,
`WithinAllowance` (a spending cap that refills over time; needs a `setAllowance` on the Roles modifier).

---

## recipient

`receiver`, `recipient`, `to`, `onBehalfOf`, `owner`, `account`, `user`, `mintRecipient`, … Who gets the tokens, the
shares, the position or the debt.

- **Recommended:** `EqualToAvatar`. Always. Every card pins these; the test suite rejects a card that doesn't.
- **If free:** whoever controls the agent sends the funds anywhere, in one call. This is the single most important
  parameter in any permission.
- **By design exceptions** (`note_receiver` in the JSON): a few protocols require a protocol contract as receiver (e.g.
  Noon's withdrawal handler, which pays the Vault later). That is pinned to the contract, not free.
- `owner` on withdraw/redeem: pin it too, or the role can spend someone else's shares that approved the Vault.

## spender

`spender` on `approve`, `operator` on `setApprovalForAll`, `authorized` on Morpho's `setAuthorization`.

- **Recommended:** `EqualTo` the protocol contract that pulls the tokens (the card names it). One permission per token.
- **If free:** approve any address, then that address takes the tokens. Equivalent to a free recipient.
- `setApprovalForAll` / `setAuthorization` hand over **every** position the Vault has in that protocol. Never free;
  prefer not to allow them at all unless an action truly needs them.
- Approve exact amounts and revoke to 0 in the same transaction (the engine does this). An unlimited standing approval
  turns any future exploit of that protocol into a drain of the Vault.

## asset

`asset`, `token`, `tokenIn`, `sellToken`, `buyToken`, `reward`, `collateral`, …

- **Recommended:** `Or` of `EqualTo` over the tokens you mean to use (the action's `tokens` list, narrowed to yours).
- **If free:** the agent can supply/swap into any token, including a fake or illiquid one; on swaps it can buy a
  worthless token with good ones. Example: CoW `signOrder` with free `sellToken`/`buyToken` lets the role sell
  anything for anything.
- On swaps, whitelist both sides separately: "sell from list A, buy from list B" is two `Or`s on two fields.

## market

`market`, `pool`, `vault`, `lender`, `comet`, `gauge`, Morpho `marketParams` (`loanToken`, `collateralToken`,
`oracle`, `irm`, `lltv`), Pendle `market`, Curve pool, Convex `_pid`.

- **Recommended:** `EqualTo` the exact instance (address or id), or an `Or` of reviewed instances. Cards mark these
  `pin_per_instance` when the instance is chosen by the operator: the JSON leaves `condition: null` with a `needs`
  line until you pin it.
- **If free:** the agent can deposit into a market/vault an attacker created: a Morpho market with a manipulable
  oracle, an ERC-4626 that keeps the assets, a Curve pool with a malicious coin. The recipient is still the Vault, but
  what comes back is worthless.

## chain

`destinationDomain`, `dstEid`, `chainId` on bridges.

- **Recommended:** `Or` of the chains where the same Vault address exists and you operate.
- **If free:** funds bridged to a chain where the Vault address isn't deployed (or is controlled by someone else).

## delegate

`delegatee`, `delegate`, CCTP `destinationCaller`, Aave `approveDelegation`'s `delegatee`.

- **Aave/Spark credit delegation** (`approveDelegation`): the delegatee can borrow **against the Vault's collateral**,
  debt on the Vault, funds to the delegatee. Treat it like a spender: `EqualTo` the protocol's gateway that uses it in
  the same transaction (the cards pin the WETH gateway). Never free.
- **Governance delegation:** `EqualToAvatar` or a named delegate. If free, voting power goes to anyone.
- **CCTP `destinationCaller`:** zero (anyone may relay) or a known relayer. If free, a chosen relayer can delay the
  mint; funds still go to `mintRecipient`, which is pinned.

## amount

`amount`, `assets`, `shares`, `wad`, `dx`, `value`, …

- **Recommended:** free (`Pass`). Amounts change every transaction.
- **To cap the blast radius:** `WithinAllowance` on the amount, with an allowance sized to what the agent should move
  per period (e.g. 500k USDC/day). The Vault owners set the allowance on the Roles modifier.
- **If free:** the agent can move the whole balance in one call. Fine when the other parameters are tight (the money
  can only go where the role allows); a cap is the extra layer against a compromised agent.

## min_out

Slippage limits: `min_dy`, `minAmountOut`, `minSyOut`, `minPtOut`, `minShares`, CoW `buyAmount`, `max…In`.

- **Roles can't compare to a price.** A role can only check that the field is above or below a constant, not that the
  trade is fair. So these stay free in every card.
- **If free:** the agent (or anyone steering it) can accept any price: sandwiches, a dump into a thin pool, a CoW
  order with `buyAmount = 1`. The loss is bounded by what the asset/market whitelists allow, not by the role.
- **Mitigate outside the role:** simulate before signing and check the delta; prefer venues that enforce a fair price
  (CoW solvers compete on the limit the order sets); cap the amount with `WithinAllowance`; keep the token lists short.

## deadline

`deadline`, `validTo`, `validDuration`, `expiry`.

- **Recommended:** free, or `LessThan` a bound. The CoW signer's `validDuration` is pinned (1800 s) because the signer
  itself enforces `validTo < now + validDuration`.
- **If free:** long-lived orders that fill later at a stale price.

## fee

`feeAmount`, `feeAmountBP`, `maxFee`, `max_upfront_fee`.

- **Recommended:** `EqualTo` 0 where the protocol allows it (CoW `feeAmountBP`), else a `LessThan` cap.
- **If free:** fees paid to whoever the fee goes to, up to the whole amount.

## referral

`referralCode`, `_referral`, `referrer`, `originCode`.

- **Recommended:** `EqualTo` 0 (or your own code). Harmless either way: referral codes don't move funds. Pin them so
  the role is exact and diffs stay clean.

## mode

Flags and enums: `interestRateMode`, `useAsCollateral`, e-mode `categoryId`, `claim`, `unwrap`, CoW `kind`,
`partiallyFillable`, `sellTokenBalance`, `appData`.

- **Recommended:** `EqualTo` the value the action needs (Aave `interestRateMode = 2`, variable) when only one makes
  sense; free when the choice only changes the Vault's own position (e-mode category, collateral on/off).
- **If free:** usually harmless for funds, but can change risk: switching e-mode or disabling collateral can push a
  position toward liquidation. Say so if you leave them free.

## position_setting

Liquity-style `annual_interest_rate`, Uniswap `tickLower`/`tickUpper`, `lt`, `discount`.

- **Recommended:** free within the Vault's own position, or bounded with `GreaterThan`/`LessThan`.
- **If free:** a bad setting hurts only the Vault's position (e.g. a rate low enough to be redeemed first), but it can
  still cost money. Flag it.

## index / id

Curve `i`/`j`, request ids, trove ids, nonces.

- **Recommended:** free. With the pool pinned, `i`/`j` only pick which of the pool's coins; ids point at the Vault's
  own requests (the protocol checks ownership). If an id could refer to someone else's object and the protocol does
  not check the caller, the card says so in a `scoping` note.

## calls

`calls[]`, `data`, `callData`, `hookData`, `params`, `options`, Pendle `optData`/fills, Gearbox multicalls.

- **Arbitrary calldata is arbitrary execution.** A free `calls` or `data` field lets the agent make the protocol (or
  the Vault, for multicall-style functions) do anything.
- **Recommended:** don't allow the function, or scope every element (`Matches` per element, each one a full function
  scope). Cards refuse to build these (`needs` / `calls_params`); `defios check` flags them `unsafe`.
- Small fixed blobs (Pendle empty `optData`, empty limit-order fills) are pinned to the empty value.

## struct

A tuple parameter (CoW `order`, Morpho `marketParams`, Pendle `TokenInput`). The JSON lists its `fields`, each with
its own class; apply the sections above field by field (`Matches` over the tuple).

---

## Beyond parameters

- **Execution options.** `send: true` only for actions that pay native ETH; `delegatecall: true` only where a card says
  (CoW's order signer is the one case). A delegatecall to any other target hands the Safe over.
- **Whole-target permissions** (`allowTarget`, "any function on this contract"): never for a token or a protocol with
  admin-looking functions. Use per-function scopes.
- **Signatures.** Roles v2 cannot scope what a Safe signs (`signMessage`, EIP-712 orders, RFQ quotes). Actions that
  need one are listed with `not_a_call` / `needs_signature`: the Vault owners sign those directly.
- **Proxies.** A permission is on an address. If the protocol upgrades its implementation, an allowed function can
  start doing something new. `catalog/index.json` records each proxy's implementation: re-check it before relying on
  an old permission.
