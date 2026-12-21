"""defios reads: live card reads + balances pinned to one block, protocols from the last book."""
import json

import pytest
from click.testing import CliRunner
from eth_abi import encode

from defios import cli as cli_mod
from defios.catalog import Catalog
from defios.chain import CallReverted, ChainError
from defios.config import default_catalog_dir, load_config
from defios.reads import live_reads, watched_protocols


class FakeRpc:
    def __init__(self):
        self.blocks = []

    def block_number(self):
        return 123

    def get_balance(self, address, block="latest"):
        self.blocks.append(block)
        return 0

    def call_raw(self, to, data, block="latest", sender=None, value=0):
        self.blocks.append(block)
        if len(data) == 4:          # no-arg reads (rates, share prices, decimals)
            return encode(["uint256"], [18])
        raise CallReverted(b"")


def test_protocols_come_from_last_book(agent_dir):
    cfg = load_config(agent_dir)
    vault = cfg.vault(None)
    vault.protocols = None
    with pytest.raises(FileNotFoundError):
        watched_protocols(cfg, vault)
    book = cfg.books_dir / vault.name / "book.yaml"
    book.parent.mkdir(parents=True, exist_ok=True)
    book.write_text("uses:\n  lido: {}\n  gearbox_v3: {}\n")
    assert watched_protocols(cfg, vault) == ["lido", "gearbox_v3"]
    assert watched_protocols(cfg, vault, ["aave_v3"]) == ["aave_v3"]


def test_live_reads_pin_one_block(agent_dir):
    cfg = load_config(agent_dir)
    vault = cfg.vault(None)
    rpc = FakeRpc()
    r = live_reads(cfg, vault, Catalog.load(default_catalog_dir(), 1), rpc, ["lido"])
    assert r["block"] == 123 and r["protocols"] == ["lido"]
    assert "lido" in r["reads"] and "tokens" in r["balances"]
    assert rpc.blocks and set(rpc.blocks) == {123}


def test_live_reads_need_rpc(agent_dir):
    cfg = load_config(agent_dir)
    with pytest.raises(ChainError):
        live_reads(cfg, cfg.vault(None), Catalog.load(default_catalog_dir(), 1), None, ["lido"])


def test_reads_command(agent_dir, monkeypatch):
    monkeypatch.setattr("defios.engine.make_rpc", lambda: FakeRpc())
    res = CliRunner().invoke(cli_mod.main, ["--root", str(agent_dir), "--format", "json", "reads", "--protocol", "lido"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["block"] == 123
