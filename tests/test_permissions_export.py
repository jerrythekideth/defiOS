"""catalog/permissions.json: generated from the cards, avatar-agnostic, every parameter classified, in sync."""
import json
from pathlib import Path

from defios.catalog import Catalog
from defios.config import default_catalog_dir
from defios.permissions_export import SENTINEL, export_permissions

ROOT = Path(__file__).resolve().parent.parent


def _params(ps):
    for p in ps:
        yield p
        yield from _params(p.get("fields", []))


def _export():
    return export_permissions(Catalog.load(default_catalog_dir()))


def test_committed_file_is_current():
    committed = json.loads((ROOT / "catalog" / "permissions.json").read_text())
    assert committed == json.loads(json.dumps(_export())), "run `defios registry export`"


def test_no_avatar_address_baked_in():
    assert SENTINEL[2:].lower() not in json.dumps(_export()).lower()


def test_every_parameter_classified_and_receivers_pinned():
    for proto, pr in _export()["protocols"].items():
        for aname, a in pr["actions"].items():
            for c in a["calls"]:
                if "not_a_call" in c:
                    continue
                assert c["selector"].startswith("0x") and len(c["selector"]) == 10
                assert "condition" in c
                for p in _params(c["params"]):
                    assert p["class"] != "other", f"{proto}.{aname}.{p['name']}: unclassified"
                    assert "warning" not in p, f"{proto}.{aname}.{p['name']}: {p['warning']}"


def test_avatar_uses_equal_to_avatar():
    supply = _export()["protocols"]["aave_v3"]["actions"]["supply"]["calls"][1]
    on_behalf = supply["condition"]["children"][2]
    assert on_behalf == {"paramType": "Static", "operator": "EqualToAvatar"}


def test_card_scoping_notes_reach_struct_fields():
    order = _export()["protocols"]["cowswap"]["actions"]["swap"]["calls"][1]["params"][0]
    fields = {f["name"]: f for f in order["fields"]}
    assert fields["sellToken"]["class"] == "asset" and "whitelist" in fields["sellToken"]["note"]
    assert fields["buyAmount"]["class"] == "min_out"
    assert fields["receiver"]["scope"] == "avatar"
