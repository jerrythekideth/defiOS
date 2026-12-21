"""Cards on several chains: one card per protocol per chain, a vault only sees its own chain's cards,
and no card may refer to a card on another chain."""
import pytest

from defios.catalog import Card, Catalog, validate_card
from defios.config import VaultConfig
from defios.logs import StaticLogs
from defios.plan import PlanError, Step, plan
from defios.registry import CHAIN_NAMES
from defios.roles.v2 import RolesV2

from .conftest import ROOT

AVATAR = "0x2C2e1c9c336bcB595B9f39720D30398a0e12E208"
ROLES = "0x96f55bc26e357C46B2E9e9B5745FeE7E7559772b"
L2 = {"arbitrum": 42161, "base": 8453, "optimism": 10, "avalanche": 43114, "plasma": 9745, "arc": 5042,
      "hyperevm": 999}


@pytest.fixture(scope="module")
def full():
    return Catalog.load(ROOT / "catalog")


def test_every_chain_card_is_named_after_its_chain(full):
    for proto, card in full.cards.items():
        cid = int(card.raw.get("chain_id") or 1)
        if cid != 1:
            assert proto.endswith("_" + CHAIN_NAMES[cid]), f"{proto} is on chain {cid}: name it <card>_{CHAIN_NAMES[cid]}"


def test_each_l2_has_a_token_card(full):
    for slug, cid in L2.items():
        assert int(full.cards[f"tokens_{slug}"].raw["chain_id"]) == cid


def test_load_for_one_chain_keeps_only_that_chain(full):
    arb = Catalog.load(ROOT / "catalog", 42161)
    assert arb.cards and all(int(c.raw["chain_id"]) == 42161 for c in arb.cards.values())
    assert "aave_v3" not in arb.cards and "aave_v3_arbitrum" in arb.cards
    main = Catalog.load(ROOT / "catalog", 1)
    assert "aave_v3" in main.cards and not any(p.endswith("_arbitrum") for p in main.cards)
    assert len(main.cards) + sum(len(Catalog.load(ROOT / "catalog", c).cards) for c in L2.values()) == len(full.cards)


def test_cross_chain_ref_is_an_error(full):
    raw = {"protocol": "x_arbitrum", "name": "x", "chain_id": 42161, "status": "draft", "reviewed": False,
           "contracts": {"USDC": {"ref": "stablecoins.USDC"}}, "actions": {}}
    card = Card("x_arbitrum", ROOT / "catalog" / "x_arbitrum" / "card.yaml", raw)
    errs = validate_card(full, card)
    assert any("stablecoins.USDC is a card on chain 1" in e for e in errs), errs


def test_plan_on_arbitrum_uses_arbitrum_addresses():
    cat = Catalog.load(ROOT / "catalog", 42161)
    ad = RolesV2(ROLES)
    st = ad.read_role("MANAGER_ROLE", StaticLogs([], 1))
    v = VaultConfig("arb", 42161, AVATAR, ROLES, "MANAGER_ROLE")
    p = plan(cat, st, ad, v, [Step("aave_v3_arbitrum.supply", "100", "USDC")], probe=False)
    # native USDC (6 decimals), not the bridged USDC.e that reports the same symbol, nor mainnet USDC
    assert p["steps"][0]["amount"] == {"human": "100", "raw": "100000000", "token": "tokens_arbitrum.USDC",
                                       "decimals": 6}
    assert not p["ok"] and "aave_v3_arbitrum.pool" in p["refused"][1]["why"]  # empty role: refused
    with pytest.raises(PlanError):
        plan(cat, st, ad, v, [Step("aave_v3.supply", "100", "USDC")], probe=False)  # mainnet card: not visible


def test_frozen_reserves_are_exit_only():
    card = Catalog.load(ROOT / "catalog", 42161).cards["aave_v3_arbitrum"]
    a = card.actions
    assert "USDC_e" in a["withdraw"]["tokens"] and "USDC_e" not in a["supply"]["tokens"]
    assert set(a["borrow"]["tokens"]) <= set(a["repay"]["tokens"])


def test_folder_layout_is_protocol_version_chain(full):
    """catalog/<protocol>/[<version or product>/]<chain>/[<market>/]card.yaml, chain = the card's chain_id."""
    for proto, card in full.cards.items():
        parts = card.path.parent.relative_to(ROOT / "catalog").parts
        chain = CHAIN_NAMES[int(card.raw.get("chain_id") or 1)]
        assert chain in parts[1:], f"{proto}: folder {'/'.join(parts)} must have its chain ({chain}) after the protocol"
        assert len(parts) - 1 - parts.index(chain) <= 1, f"{proto}: at most one folder (the market) below the chain"


def test_catalog_readme_is_up_to_date(full):
    from defios.registry import Registry
    assert (ROOT / "catalog" / "README.md").read_text() == Registry.from_catalog(full).catalog_md() + "\n", \
        "run `defios registry export`"
