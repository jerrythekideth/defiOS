"""flex.* : any Flex market by its TroveManager address. The Registry's market_status must equal 1 (a status
read with `expect:`), and the market's Lender must name the TroveManager back (`require_self:`)."""
import pytest
from eth_utils import to_checksum_address

from defios.catalog import Catalog
from defios.chain import ChainError
from defios.lookups import LookupFailed, resolve

from .conftest import ROOT

TM = to_checksum_address("0x" + "7a" * 20)
LENDER = to_checksum_address("0x" + "1e" * 20)


@pytest.fixture(scope="module")
def catalog():
    return Catalog.load(ROOT / "catalog")


class FlexRpc:
    def __init__(self, catalog, status=1, lender_tm=TM, collateral="lido.wstETH"):
        self.registry = catalog.resolve_contract("flex.registry", "x")
        self.weth = catalog.resolve_contract("weth.WETH", "x")
        self.coll = catalog.resolve_contract(collateral, "x") if "." in collateral else collateral
        self.status, self.lender_tm = status, lender_tm

    def call(self, to, sig, args, out_types):
        if sig == "market_status(address)" and to == self.registry:
            return self.status if args[0] == TM else 0
        if to == TM:
            return {"lender()": LENDER, "borrow_token()": self.weth, "collateral_token()": self.coll}[sig]
        if sig == "TROVE_MANAGER()" and to == LENDER:
            return self.lender_tm
        if sig == "decimals()":
            return 18
        if sig == "symbol()":
            return "ysWETH"
        raise ChainError(f"unexpected {sig} on {to}")

    def request(self, method, params):
        raise ChainError("no eth_call in this fake")

    def call_raw(self, *a, **k):
        raise ChainError("no eth_call in this fake")


def test_endorsed_market_resolves_lender_and_tokens(catalog):
    v = resolve(catalog, "flex", catalog.cards["flex"].actions["lend"], {"market_address": TM.lower()}, FlexRpc(catalog))
    assert v["any_market"] == TM and v["any_market.lender"] == LENDER
    assert {"any_market", "any_market.lender"} <= v["_pinned"]
    assert v["_lookup_checks"]["any_market"] == "registry.market_status"
    v = resolve(catalog, "flex", catalog.cards["flex"].actions["open_trove"], {"market_address": TM}, FlexRpc(catalog))
    assert v["any_trove_market.collateral_token"] == catalog.resolve_contract("lido.wstETH", "x")


@pytest.mark.parametrize("case,match", [
    ("unendorsed", "not recognised"),          # market_status 2 (UNENDORSED)
    ("never_endorsed", "not recognised"),      # market_status 0
    ("lender_elsewhere", "point back"),        # Lender.TROVE_MANAGER() is another contract
    ("uncatalogued_collateral", "verified"),   # trove actions need a catalogued collateral token
])
def test_flex_market_refuses(catalog, case, match):
    rpc = {"unendorsed": FlexRpc(catalog, status=2), "never_endorsed": FlexRpc(catalog, status=0),
           "lender_elsewhere": FlexRpc(catalog, lender_tm="0x" + "99" * 20),
           "uncatalogued_collateral": FlexRpc(catalog, collateral="0x" + "ac" * 20)}[case]
    act = "open_trove" if case == "uncatalogued_collateral" else "lend"
    with pytest.raises(LookupFailed, match=match):
        resolve(catalog, "flex", catalog.cards["flex"].actions[act], {"market_address": TM}, rpc)


def test_status_read_must_return_the_exact_integer(catalog):
    """A bool `True` (== 1 in Python) must not pass an `expect: 1` status check."""
    with pytest.raises(LookupFailed, match="not recognised"):
        resolve(catalog, "flex", catalog.cards["flex"].actions["lend"], {"market_address": TM},
                FlexRpc(catalog, status=True))


def _permit_and_plan(catalog, refs, params, steps, rpc=None):
    import defios.permit as P
    from defios.config import VaultConfig
    from defios.plan import Step, plan
    from defios.roles.base import RoleState
    from defios.roles.v2 import RolesV2
    from .conftest import AVATAR
    mod = "0x" + "77" * 20
    seen, orig = [], P.apply_ops
    P.apply_ops = lambda st, ops: seen.append(orig(st, ops)) or seen[-1]
    try:
        vault = VaultConfig("t", 1, AVATAR, mod, "R")
        r = P.permit(catalog, RoleState("v2", 1, mod, "R", 0, "t"), RolesV2(mod), vault, refs, params=params, rpc=rpc)
    finally:
        P.apply_ops = orig
    assert r["ok"], r
    return plan(catalog, seen[0], RolesV2(mod), vault, [Step(*s) for s in steps], rpc=rpc), seen[0], vault


def test_flex_permit_then_plan_lend_and_trove(catalog):
    rpc, m = FlexRpc(catalog), {"market_address": TM}
    trove = {**m, "trove_id": "1"}
    p, state, vault = _permit_and_plan(catalog, ["flex.lend", "flex.open_trove", "flex.repay", "flex.close_trove"], m, [
        ("flex.lend", "1", None, m),
        ("flex.open_trove", "2", None, {**m, "owner_index": "0", "debt": "10", "prev_id": "0", "next_id": "0",
                                         "rate": "50", "max_upfront_fee": "1", "min_borrow_out": "0",
                                         "min_collateral_out": "0"}),
        ("flex.repay", "0.1", None, trove), ("flex.close_trove", "1", None, trove)], rpc)
    assert p["ok"], p["refused"]
    assert {c["to"] for c in p["calls"]} >= {TM, LENDER}
    # the role is pinned to that market: another endorsed market (its own Lender) is refused
    from defios.plan import Step, plan
    from defios.roles.v2 import RolesV2
    tm2, lender2 = to_checksum_address("0x" + "7b" * 20), to_checksum_address("0x" + "2e" * 20)
    rpc2 = FlexRpc(catalog)
    base = rpc2.call
    rpc2.call = lambda to, sig, a, o: (1 if sig == "market_status(address)" and a[0] == tm2 else
                                       lender2 if to == tm2 and sig == "lender()" else
                                       base(TM, sig, a, o) if to == tm2 else
                                       tm2 if to == lender2 and sig == "TROVE_MANAGER()" else base(to, sig, a, o))
    other = plan(catalog, state, RolesV2(vault.roles_modifier), vault,
                 [Step("flex.lend", "1", None, {"market_address": tm2})], rpc=rpc2)
    assert not other["ok"]


def test_yield_basis_permit_then_plan(catalog):
    p, _, _ = _permit_and_plan(catalog, ["yield_basis.deposit_weth", "yield_basis.withdraw_weth", "yield_basis.stake_weth",
                                   "yield_basis.unstake", "yield_basis.claim_yb"], {}, [
        ("yield_basis.deposit_weth", "1", None, {"min_shares": "1"}),
        ("yield_basis.stake_weth", "0.5", None, {}),
        ("yield_basis.unstake", "0.2", "yield_basis.yb_WETH_gauge", {}),
        ("yield_basis.withdraw_weth", "0.5", None, {"min_out": "1"}),
        ("yield_basis.claim_yb", None, "yield_basis.yb_WETH_gauge", {})])
    assert p["ok"], p["refused"]
