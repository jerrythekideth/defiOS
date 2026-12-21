# defiOS

**A database of DeFi protocols for AI agents that operate a Safe through a
[Zodiac Roles](https://github.com/gnosisguild/zodiac-modifier-roles) modifier.**

For every protocol it covers: the contracts (verified, with proofs), every action as the exact function calls it
makes, and every parameter of every call: what it is, whether to pin it to your Safe, whitelist it or leave it free,
and what can go wrong if you don't. An agent reads it and builds tight Roles permissions ("let my role supply these 5
tokens and borrow these 2 on Aave", "swap these tokens for those on CoW") without inventing a single address.

73 cards · 584 actions · 874 function calls · Ethereum, Arbitrum, Base, Optimism, Avalanche, Plasma, Arc and HyperEVM.
One card per protocol per chain: `aave_v3` is mainnet, `aave_v3_arbitrum` the same protocol on Arbitrum.

## Two ways to use it

1. **Read it (no code).** Point your agent at [`skills/defios-permissions`](skills/defios-permissions/SKILL.md).
   It looks actions up in [`catalog/permissions.json`](catalog/permissions.json), applies the scoping advice in
   [`catalog/SCOPING.md`](catalog/SCOPING.md), and writes a Zodiac Roles permissions JSON for the Safe's owners to
   apply (Zodiac Roles app or `zodiac-roles-sdk`). Worked examples in
   [`skills/defios-permissions/examples`](skills/defios-permissions/examples).
2. **Run the optional engine** (`defios`, Python). For agents that operate a vault day to day: it reads the live
   role and positions from chain, merges permissions against what the role already allows, attacks each call with
   hostile variants, plans transactions, simulates them on a fork and queues them for humans to sign. Manual:
   [`AGENTS.md`](AGENTS.md) and [`skills/defios`](skills/defios/SKILL.md). Quickstart below.

## Map for agents: where to find what

| you need | look in |
|---|---|
| the action for a request ("supply USDC on Aave", "bridge USDC to Arbitrum") | [`catalog/ACTIONS.md`](catalog/ACTIONS.md): every action on one page, with its token list and a one-line summary |
| the permissions for an action: targets, selectors, every parameter's class and scope, the ready Roles condition | [`catalog/permissions.json`](catalog/permissions.json) |
| whether to pin, whitelist or free a parameter, and the risk | [`catalog/SCOPING.md`](catalog/SCOPING.md), then the parameter's `note` in `permissions.json` |
| where a card lives (protocol → version → chain) | [`catalog/README.md`](catalog/README.md): every card id with its folder, Ethereum first, then chains by TVL |
| the facts behind an action: sources, notes, UI routes to avoid, permissions you don't need | `catalog/<protocol>/[<version>/]<chain>/card.yaml` (+ `NOTES.md`) |
| an address, or what an address is | [`catalog/index.json`](catalog/index.json): every deployment with its verification status, proofs and proxy implementation |
| a token (address, decimals, verified or not) | [`catalog/TOKENS.md`](catalog/TOKENS.md) |
| a curated vault or pool (kpkUSDC, kpkwstETH …) | the curator's card ([`catalog/kpk/ethereum`](catalog/kpk/ethereum)) |
| the card format | [`catalog/SCHEMA.md`](catalog/SCHEMA.md) (cards, actions, `scoping` notes), [`catalog/REGISTRY.md`](catalog/REGISTRY.md) (records, proofs) |
| how to add a protocol, market, vault or action | [`catalog/ADDING.md`](catalog/ADDING.md), then [`CONTRIBUTING.md`](CONTRIBUTING.md) |

Trust levels: a card is `reviewed` once a human checked every address against an onchain proof or a second source;
34 of 46 are today, the rest are `draft` (say so when you rely on one). `catalog/ACTIONS.md`, `TOKENS.md`,
`index.json` and `permissions.json` are generated from the cards; edit the cards, never those files.

Naming conventions in cards:

* **One card per market** when a protocol has several: `aave_v3` (Core),
  `aave_v3_prime`, `aave_v3_etherfi`, `spark` (SparkLend + Spark savings),
  `aave_v4`. Protocol-wide contracts (governance, staking, GHO) sit in `aave`.
* **Verb names** are plain: `supply`, `withdraw`, `borrow`, `repay`, `stake`,
  `unstake`, `claim_rewards`, `deposit_<thing>`, `bridge_to_<chain>`.
  `<verb>_eth` is the native-ETH route (WETH gateway); `<verb>_other` is the
  same verb for the market's other tokens when `<verb>` holds the stablecoins.
* **`--token` picks from `tokens:`**: a reserve on a lending market, or a vault
  when the action also has `input:` (`morpho_vaults.deposit_usdc=1000 --token
  KPK_USDC_Prime`: the amount is USDC, the vault is KPK_USDC_Prime).
* **Exit-only cards** list only withdraw / repay actions (e.g. `aave_v3_etherfi`,
  whose caps are closed).

## Engine quickstart (optional)

```bash
git clone <this repo> DeFi_os
pip install -e DeFi_os            # Python >= 3.10
# optional, for fork simulation: Foundry's anvil on PATH (https://getfoundry.sh, or the
# foundry_stable_linux_amd64.tar.gz release binary; only `anvil` is needed)

# in YOUR agent repo (private), not in DeFi_os:
cp ../DeFi_os/defios.example.yaml defios.yaml   # fill in your addresses
cp ../DeFi_os/.env.example .env                 # RPC_URL, ETHERSCAN_API_KEY, SAFE_API_KEY
defios doctor
defios --format text state
defios --format text check
```

Point your agent at `AGENTS.md` (the manual and rules) and, for OpenClaw or
Claude Code, at `skills/defios/SKILL.md` (and `skills/defios-tokens`, `skills/defios-simulate`, `skills/defios-merkl`, `skills/defios-morpho`, `skills/defios-pendle` for tokens, simulation, Merkl rewards, any Morpho vault or market and any Pendle market).

Optional MCP server exposing the same functions as tools:
`pip install -e "DeFi_os[mcp]"` then `DEFIOS_ROOT=/path/to/agent-repo python -m defios.mcp`. Tools: doctor, sync,
state, check, whois, resolve, recipe, actions, plan, permit, simulate and propose (dry run only; `--send` stays on the CLI).

## Three repos

```
DeFi_os/                    public · this repo · no user data
├── AGENTS.md               the agent manual and rules
├── skills/                 AgentSkills-format skills (OpenClaw, Claude Code): defios, defios-tokens, defios-simulate, defios-merkl, defios-morpho, defios-pendle
├── catalog/<protocol>/[<version>/]<chain>/     card.yaml (+ NOTES.md): public protocol facts
├── defios/                 Python engine: roles/ (v2 adapter, v3 slot), sync, check, doctor, cli, mcp,
│                           plan (intent -> calls.json), tx (MultiSend + execTransactionWithRole),
│                           propose (Safe queue), balances
└── tests/                  offline tests (anonymized Roles v2 event fixture)

your-agent/                 private · one per operator/agent
├── defios.yaml · .env      vault, roles modifier, role key, operator, proposer; keys in env only
├── books/<vault>/          generated by `defios sync`; commit it so history is diffable
└── memory/ · skills/       the agent's own; one line points to DeFi_os/AGENTS.md

your-permissions/           public or private audit trail of permission batches
└── <vault>/<MMYYYY>/*.json Safe Tx Builder JSON, proposed on the Vault by a human
```

## Safety model

* **Role state is always from chain.** Roles v2 keeps conditions in packed
  bytecode with no read function, so `defios` replays the modifier's own events
  (Etherscan v2 `getLogs` or plain JSON-RPC `eth_getLogs`, chunked) up to the
  latest block on every command. `role.lock.json` is only a snapshot for diffs.
* **Live confirmation.** With `RPC_URL` and an Operator configured, `check`
  confirms each verdict by `eth_call`ing `execTransactionWithRole` from the
  Operator (shouldRevert = false) and decoding `ConditionViolation` (0xd0a9bf58).
* **Receivers pinned.** Cards mark every receiver/recipient/owner/onBehalfOf/to
  parameter as `$AVATAR`; the test suite rejects a card that leaves one free.
* **Arrays of calls** (Gearbox `calls[]`, multicalls) must be scoped element by
  element; `check` tries an arbitrary inner call and flags the action `unsafe` if
  it passes.
* **Execution options** are plain calls unless the card says otherwise (CoW's
  order signer is the one delegatecall); extra Send/DelegateCall is linted.
* **Two queues.** The agent proposes executions to the Operator Safe. Permission
  changes are Vault transactions: the agent hands the human a Tx Builder JSON.
* **Roles versions** sit behind one adapter interface (`defios/roles/base.py`);
  `v2.py` today, `v3.py` when Roles v3 ships. `doctor` detects the version.

## Commands

| command | does |
|---|---|
| `defios doctor` | Vault modules + guard, Roles version / owner / avatar / target, Operator enabled + role member, proposer is an Operator delegate, keys present |
| `defios sync` | replays the role, runs card reads, checks every action, pulls both Safe queues, writes `books/<vault>/book.yaml` and `role.lock.json` (with a diff against the previous lock) |
| `defios state` | sync, then a plain summary of holdings and allowed / missing / unsafe actions |
| `defios reads [--protocol X] [--no-balances]` | live card `reads:` and token balances pinned to the latest block, without the role replay: seconds instead of a minute. For watchers and quick checks; protocols default to defios.yaml `protocols`, else the last book |
| `defios check` | per-action `allowed` / `missing` / `unsafe` / `needs_signature` plus role lints |
| `defios decode <batch.json>` | decodes a Tx Builder batch of Roles changes, conditions as a tree |
| `defios plan <card>.<action>[=amount] … [--token T] [--intent json]` | M2: resolves card/alias, converts amounts with token decimals, builds every call (approves included, receivers = Vault), checks each against the role (+ eth_call probe with RPC); refuses missing/unsafe (exit 3), else writes `calls.json` and prints the Operator Safe tx preview. Flow: plan → human reads → propose dry run → `--send` |
| `defios permit <card>.<action> … [--token T] [--replace]` | builds the Roles permission batch for card actions: conditions from the card, merged with the live role (existing approve spenders kept), verified on a copy (calls allowed, hostile variants rejected, nothing that works today broken, no new high lint); writes a Safe Tx Builder JSON for the Vault queue, or refuses (exit 3) |
| `defios simulate [--batch b.json] [--calls calls.json] [--block N]` | starts `anvil --fork-url $RPC_URL`, impersonates the Roles owner (batch) and the Operator (calls), sends exactly what those Safes would send; reports per-tx success or the decoded revert (Roles `ConditionViolation` names the check), gas, the Vault's token deltas from Transfer logs and every allowance still open. `plan` and `permit` do this by themselves when `RPC_URL` and `anvil` are available (`--no-simulate` skips). `--tenderly` runs the same bundle on Tenderly instead and prints a dashboard link per transaction (`TENDERLY_ACCESS_KEY`, `TENDERLY_ACCOUNT`, `TENDERLY_PROJECT`) |
| `defios propose --file calls.json [--send]` | M2: wraps engine-built calls in `execTransactionWithRole` (MultiSend when several), picks a non-colliding Operator nonce, computes the SafeTxHash, signs as a delegate; prints everything (dry run) unless `--send` posts it to the Safe Transaction Service. Never signs as an owner, never executes |
| `defios catalog` | lists and validates cards |
| `defios whois 0x…` | what an address is, and whether it is verified (see `catalog/REGISTRY.md`) |
| `defios registry verify` / `export` | re-run onchain proofs; write `catalog/index.json` (for non-Python consumers), `catalog/ACTIONS.md` and `catalog/TOKENS.md` |

Global options: `--root <agent repo>`, `--vault <name>`, `--format both|json|text`,
`--logs-file <json>` (offline replay), `--offline` (ignore `RPC_URL`).

## Cards

See [`catalog/SCHEMA.md`](catalog/SCHEMA.md); the full action list is
[`catalog/ACTIONS.md`](catalog/ACTIONS.md) and `defios catalog` lists cards.

Other chains (`<card>_<chain>`; each chain also has a `tokens_<chain>` card with its tokens and native-coin wrap):

| chain | id | cards |
|---|---|---|
| Arbitrum | 42161 | aave_v3_arbitrum, morpho_markets_arbitrum, morpho_vaults_arbitrum, cowswap_arbitrum |
| Base | 8453 | aave_v3_base, morpho_markets_base, morpho_vaults_base, cowswap_base |
| Optimism | 10 | aave_v3_optimism, morpho_markets_optimism, morpho_vaults_optimism (no CoW: no order signer deployed) |
| Avalanche | 43114 | aave_v3_avalanche, cowswap_avalanche (Morpho is not deployed there) |
| Plasma | 9745 | aave_v3_plasma, cowswap_plasma |
| Arc | 5042 | aave_v4_arc, morpho_markets_arc, morpho_vaults_arc (Vault v2 only) |
| HyperEVM | 999 | morpho_markets_hyperevm, morpho_vaults_hyperevm |

Ethereum mainnet:

* Lending: aave_v3 (Core), aave_v3_prime, aave_v3_etherfi, aave_v4, spark,
  compound_v3, fluid, gearbox_v3, morpho_vaults.
* ETH staking and restaking: lido, rocket_pool, stader, stakewise_v3, ankr,
  etherfi (incl. Veda Liquid ETH and Liquid USD), weth.
* Stables and savings: stablecoins, sky (USDS, sUSDS, sDAI, stUSDS, rewards),
  ethena, aave (stkAAVE, sGho), avant, strata, dialectic, infinifi, tokemak,
  upshift, noon, re, flying_tulip, threejane, yo, makina, origin_arm, liminal.
* DEX, LP and yield trading: cowswap, uniswap_v3, curve, convex, pendle.
* Bridges: cctp (Circle USDC).
* Tokens with no protocol card of their own: tokens.
* Curators: kpk (Gearbox v3 pools, Morpho Vault V2 vaults, their admin Safes).

Every address is checked onchain where possible (`defios registry verify`):
the protocol's own registry, or the contract reporting its counterpart
(`asset()`, `pool()`, `owner()` …). Unknown ones are `TODO`. How to add a
protocol, pool, market or action: [`catalog/ADDING.md`](catalog/ADDING.md).

## Development

```bash
pip install -e ".[dev]"
pytest
```

Tests are offline (the Safe Transaction Service and RPC are mocked). `tests/fixtures/role_v2_logs.json` is a synthetic Roles v2
event log built by `tests/build_fixture.py` from anonymized permission batches.

## License

MIT
