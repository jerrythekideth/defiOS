from defios.chain import ETHERSCAN_API, explorer_api
from defios.config import CHAINS, SAFE_TX_SERVICE


def test_avalanche_uses_routescan(monkeypatch):
    monkeypatch.delenv("EXPLORER_API_URL_43114", raising=False)
    assert "routescan.io" in explorer_api(43114)
    assert explorer_api(1) == ETHERSCAN_API


def test_explorer_override(monkeypatch):
    monkeypatch.setenv("EXPLORER_API_URL_1", "https://example.test/api")
    assert explorer_api(1) == "https://example.test/api"


def test_avalanche_chain_and_safe_service():
    assert CHAINS["avax"] == 43114
    assert SAFE_TX_SERVICE[43114] == "avax"
