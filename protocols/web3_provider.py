"""
Multi-chain Web3 provider manager.

Creates and caches one Web3 instance per chain. Supports overriding RPC URLs
via environment variables (e.g. ARBITRUM_RPC_URL).
"""

from __future__ import annotations

import logging
import os

from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware

from config.settings import CHAINS, ChainConfig

logger = logging.getLogger(__name__)

_providers: dict[str, Web3] = {}


def get_web3(chain_key: str) -> Web3:
    """Return a cached Web3 instance for the given chain key."""
    if chain_key in _providers:
        return _providers[chain_key]

    chain_cfg = CHAINS.get(chain_key)
    if chain_cfg is None:
        raise ValueError(f"Unknown chain: {chain_key}. Valid keys: {list(CHAINS)}")

    # Allow overriding RPC URL via env var (e.g. ARBITRUM_RPC_URL)
    env_key = f"{chain_key.upper()}_RPC_URL"
    rpc_url = os.environ.get(env_key, chain_cfg.rpc_url)

    logger.info("Connecting to %s via %s", chain_cfg.name, rpc_url)
    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 30}))

    # L2s based on OP-stack return non-standard extraData, so inject POA middleware
    w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)

    if not w3.is_connected():
        logger.warning("Web3 not connected to %s — RPC may be down or rate-limited", chain_cfg.name)

    _providers[chain_key] = w3
    return w3


def get_chain_config(chain_key: str) -> ChainConfig:
    """Return the ChainConfig for a given key."""
    cfg = CHAINS.get(chain_key)
    if cfg is None:
        raise ValueError(f"Unknown chain: {chain_key}")
    return cfg


def get_gas_price_wei(chain_key: str) -> int:
    """Fetch current gas price for the chain in wei."""
    w3 = get_web3(chain_key)
    return w3.eth.gas_price


def get_eth_price_usd(chain_key: str) -> float:
    """
    Fetch ETH price in USD from the Aave oracle on-chain.

    Falls back to a sensible default if the call fails, so the dashboard
    never crashes on a transient RPC error.
    """
    from config.settings import AAVE_V3
    from protocols.abis import AAVE_V3_ORACLE_ABI

    WETH_ADDRESSES = {
        "arbitrum": "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1",
        "optimism": "0x4200000000000000000000000000000000000006",
        "base": "0x4200000000000000000000000000000000000006",
    }

    try:
        w3 = get_web3(chain_key)
        aave_cfg = AAVE_V3.get(chain_key)
        if aave_cfg is None:
            return 3000.0  # fallback

        oracle = w3.eth.contract(
            address=Web3.to_checksum_address(aave_cfg.oracle),
            abi=AAVE_V3_ORACLE_ABI,
        )
        weth = WETH_ADDRESSES.get(chain_key)
        if weth is None:
            return 3000.0

        # Aave oracle prices are in base currency units (USD with 8 decimals)
        price_raw = oracle.functions.getAssetPrice(
            Web3.to_checksum_address(weth)
        ).call()
        return price_raw / 1e8
    except Exception:
        logger.exception("Failed to fetch ETH price from %s oracle", chain_key)
        return 3000.0
