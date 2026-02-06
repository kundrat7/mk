"""
Aave V3 lending protocol integration.

Provides functions to:
  - Discover borrowers by scanning VariableDebtToken Transfer events
  - Read per-account health factors via Pool.getUserAccountData
  - Fetch reserve configuration for liquidation bonus calculation
  - Scan historical LiquidationCall events
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from web3 import Web3

from config.settings import AAVE_V3, AaveV3Addresses, MonitorConfig
from protocols.abis import (
    AAVE_V3_DATA_PROVIDER_ABI,
    AAVE_V3_LIQUIDATION_EVENT_ABI,
    AAVE_V3_ORACLE_ABI,
    AAVE_V3_POOL_ABI,
    ERC20_TRANSFER_EVENT_ABI,
)
from protocols.web3_provider import get_web3

logger = logging.getLogger(__name__)

# Zero address constant
ZERO = "0x0000000000000000000000000000000000000000"


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class AaveAccountData:
    chain: str
    protocol: str
    user: str
    total_collateral_usd: float
    total_debt_usd: float
    health_factor: float
    liquidation_threshold: float  # basis points
    ltv: float  # basis points


@dataclass
class AaveLiquidationEvent:
    chain: str
    block_number: int
    tx_hash: str
    collateral_asset: str
    debt_asset: str
    user: str
    debt_covered: int
    collateral_liquidated: int
    liquidator: str


# ---------------------------------------------------------------------------
# Contract helpers
# ---------------------------------------------------------------------------

def _get_contracts(chain_key: str):
    """Return Pool, DataProvider, and Oracle contract instances."""
    w3 = get_web3(chain_key)
    addrs: AaveV3Addresses = AAVE_V3[chain_key]

    pool = w3.eth.contract(
        address=Web3.to_checksum_address(addrs.pool),
        abi=AAVE_V3_POOL_ABI,
    )
    data_provider = w3.eth.contract(
        address=Web3.to_checksum_address(addrs.pool_data_provider),
        abi=AAVE_V3_DATA_PROVIDER_ABI,
    )
    oracle = w3.eth.contract(
        address=Web3.to_checksum_address(addrs.oracle),
        abi=AAVE_V3_ORACLE_ABI,
    )
    return w3, pool, data_provider, oracle


# ---------------------------------------------------------------------------
# Borrower discovery
# ---------------------------------------------------------------------------

def discover_borrowers(chain_key: str, lookback_blocks: int = 50_000) -> set[str]:
    """
    Discover addresses that currently have debt on Aave V3 by scanning
    VariableDebtToken Transfer events (mint events from address(0)).

    This is an approximation — we collect addresses that received debt tokens
    in the recent window. Some may have repaid since, but getUserAccountData
    will filter them out.
    """
    w3, pool, data_provider, _ = _get_contracts(chain_key)
    borrowers: set[str] = set()

    try:
        reserves = data_provider.functions.getAllReservesTokens().call()
    except Exception:
        logger.exception("Failed to fetch reserve list on %s", chain_key)
        return borrowers

    latest_block = w3.eth.block_number
    from_block = max(0, latest_block - lookback_blocks)

    for symbol, token_addr in reserves:
        try:
            token_addrs = data_provider.functions.getReserveTokensAddresses(
                Web3.to_checksum_address(token_addr)
            ).call()
            variable_debt_token = token_addrs[2]  # variableDebtTokenAddress
        except Exception:
            logger.debug("Skipping reserve %s — cannot fetch token addresses", symbol)
            continue

        # Build Transfer event filter for mints (from = 0x0)
        debt_contract = w3.eth.contract(
            address=Web3.to_checksum_address(variable_debt_token),
            abi=ERC20_TRANSFER_EVENT_ABI,
        )

        try:
            events = debt_contract.events.Transfer.get_logs(
                from_block=from_block,
                to_block=latest_block,
                argument_filters={"from": Web3.to_checksum_address(ZERO)},
            )
            for evt in events:
                borrowers.add(evt["args"]["to"])
        except Exception:
            # Some RPCs disallow wide log ranges; degrade gracefully
            logger.debug(
                "Failed to scan Transfer events for %s on %s (block range too wide?)",
                symbol, chain_key,
            )

    logger.info("Discovered %d potential borrowers on Aave V3 / %s", len(borrowers), chain_key)
    return borrowers


# ---------------------------------------------------------------------------
# Health factor reads
# ---------------------------------------------------------------------------

def get_account_data(chain_key: str, user: str) -> AaveAccountData | None:
    """Fetch aggregated account data for a single user."""
    _, pool, _, _ = _get_contracts(chain_key)

    try:
        result = pool.functions.getUserAccountData(
            Web3.to_checksum_address(user)
        ).call()
    except Exception:
        logger.debug("getUserAccountData failed for %s on %s", user, chain_key)
        return None

    total_collateral_base, total_debt_base, _, liq_threshold, ltv, health_factor = result

    # Aave returns monetary values in "base currency" units (USD with 8 decimals)
    # and health factor as a ray (1e18)
    if total_debt_base == 0:
        return None  # no debt → not at risk

    return AaveAccountData(
        chain=chain_key,
        protocol="aave_v3",
        user=user,
        total_collateral_usd=total_collateral_base / 1e8,
        total_debt_usd=total_debt_base / 1e8,
        health_factor=health_factor / 1e18,
        liquidation_threshold=liq_threshold / 100,  # bps → percentage
        ltv=ltv / 100,
    )


def get_at_risk_accounts(
    chain_key: str,
    config: MonitorConfig,
) -> list[AaveAccountData]:
    """
    Scan for borrowers whose health factor is below the configured threshold.
    """
    borrowers = discover_borrowers(chain_key, lookback_blocks=config.history_blocks)
    at_risk: list[AaveAccountData] = []

    for user in borrowers:
        account = get_account_data(chain_key, user)
        if account is None:
            continue
        if account.health_factor < config.health_factor_threshold:
            at_risk.append(account)

    at_risk.sort(key=lambda a: a.health_factor)
    logger.info(
        "Found %d at-risk accounts on Aave V3 / %s (threshold %.2f)",
        len(at_risk), chain_key, config.health_factor_threshold,
    )
    return at_risk


# ---------------------------------------------------------------------------
# Reserve configuration for profit estimation
# ---------------------------------------------------------------------------

def get_liquidation_bonus(chain_key: str, asset: str) -> float:
    """
    Return the liquidation bonus for a given reserve asset as a multiplier.
    E.g. 10500 (bps) → 1.05 → liquidator receives 5% bonus.
    """
    _, _, data_provider, _ = _get_contracts(chain_key)
    try:
        config_data = data_provider.functions.getReserveConfigurationData(
            Web3.to_checksum_address(asset)
        ).call()
        # liquidationBonus is in basis points with 10000 = 100%
        return config_data[3] / 10_000
    except Exception:
        logger.debug("Cannot get liquidation bonus for %s on %s", asset, chain_key)
        return 1.05  # reasonable default


def get_asset_price_usd(chain_key: str, asset: str) -> float:
    """Return the Aave oracle price for an asset in USD (8-decimal base)."""
    _, _, _, oracle = _get_contracts(chain_key)
    try:
        raw = oracle.functions.getAssetPrice(
            Web3.to_checksum_address(asset)
        ).call()
        return raw / 1e8
    except Exception:
        return 0.0


# ---------------------------------------------------------------------------
# Historical liquidation events
# ---------------------------------------------------------------------------

def get_liquidation_events(
    chain_key: str, lookback_blocks: int = 50_000
) -> list[AaveLiquidationEvent]:
    """Fetch recent LiquidationCall events from the Aave V3 Pool."""
    w3 = get_web3(chain_key)
    addrs = AAVE_V3[chain_key]

    pool = w3.eth.contract(
        address=Web3.to_checksum_address(addrs.pool),
        abi=AAVE_V3_POOL_ABI + AAVE_V3_LIQUIDATION_EVENT_ABI,
    )

    latest = w3.eth.block_number
    from_block = max(0, latest - lookback_blocks)

    events: list[AaveLiquidationEvent] = []
    try:
        raw_events = pool.events.LiquidationCall.get_logs(
            from_block=from_block, to_block=latest,
        )
        for evt in raw_events:
            events.append(
                AaveLiquidationEvent(
                    chain=chain_key,
                    block_number=evt["blockNumber"],
                    tx_hash=evt["transactionHash"].hex(),
                    collateral_asset=evt["args"]["collateralAsset"],
                    debt_asset=evt["args"]["debtAsset"],
                    user=evt["args"]["user"],
                    debt_covered=evt["args"]["debtToCover"],
                    collateral_liquidated=evt["args"]["liquidatedCollateralAmount"],
                    liquidator=evt["args"]["liquidator"],
                )
            )
    except Exception:
        logger.exception("Failed to fetch liquidation events on %s", chain_key)

    logger.info("Found %d liquidation events on Aave V3 / %s", len(events), chain_key)
    return events
