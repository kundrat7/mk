"""
Compound V3 (Comet) lending protocol integration.

Compound V3 uses a single-asset-borrow model — each Comet market has one
base token (e.g. USDC) and multiple collateral assets. Accounts borrow the
base token and supply collateral assets.

Key differences from Aave:
  - No explicit "health factor" — instead, `isLiquidatable` returns a bool.
  - We compute an approximate health factor as:
        HF = (sum of collateral_value * liquidateCollateralFactor) / borrow_value
  - Liquidation ("absorption") is triggered by calling `absorb`, which
    socialises bad debt or gives the absorber a reward.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from web3 import Web3

from config.settings import COMPOUND_V3, CompoundV3Addresses, MonitorConfig
from protocols.abis import (
    COMPOUND_V3_ABSORB_EVENT_ABI,
    COMPOUND_V3_COMET_ABI,
    ERC20_TRANSFER_EVENT_ABI,
)
from protocols.web3_provider import get_web3

logger = logging.getLogger(__name__)

ZERO = "0x0000000000000000000000000000000000000000"


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class CompoundAccountData:
    chain: str
    protocol: str
    user: str
    total_collateral_usd: float
    total_debt_usd: float
    health_factor: float  # synthetic, calculated


@dataclass
class CompoundLiquidationEvent:
    chain: str
    block_number: int
    tx_hash: str
    absorber: str
    borrower: str
    asset: str
    collateral_absorbed: int
    usd_value: int


# ---------------------------------------------------------------------------
# Contract helpers
# ---------------------------------------------------------------------------

@dataclass
class _AssetInfo:
    """Parsed result from Comet.getAssetInfo."""
    asset: str
    price_feed: str
    scale: int
    borrow_collateral_factor: float
    liquidate_collateral_factor: float


def _get_comet(chain_key: str):
    w3 = get_web3(chain_key)
    addrs: CompoundV3Addresses = COMPOUND_V3[chain_key]
    comet = w3.eth.contract(
        address=Web3.to_checksum_address(addrs.comet_usdc),
        abi=COMPOUND_V3_COMET_ABI,
    )
    return w3, comet, addrs


def _get_asset_infos(chain_key: str) -> list[_AssetInfo]:
    """Fetch info for all collateral assets in the Comet market."""
    _, comet, _ = _get_comet(chain_key)
    num_assets: int = comet.functions.numAssets().call()
    infos: list[_AssetInfo] = []
    for i in range(num_assets):
        raw = comet.functions.getAssetInfo(i).call()
        infos.append(
            _AssetInfo(
                asset=raw[1],
                price_feed=raw[2],
                scale=raw[3],
                borrow_collateral_factor=raw[4] / 1e18,
                liquidate_collateral_factor=raw[5] / 1e18,
            )
        )
    return infos


# ---------------------------------------------------------------------------
# Borrower discovery
# ---------------------------------------------------------------------------

def discover_borrowers(chain_key: str, lookback_blocks: int = 50_000) -> set[str]:
    """
    Discover borrowers by scanning the Comet contract for Withdraw events
    of the base token (indicating borrows). We use Transfer events from the
    Comet address itself as a proxy for withdraw/borrow activity.
    """
    w3, comet, addrs = _get_comet(chain_key)
    borrowers: set[str] = set()

    latest = w3.eth.block_number
    from_block = max(0, latest - lookback_blocks)

    base_token = comet.functions.baseToken().call()
    base_contract = w3.eth.contract(
        address=Web3.to_checksum_address(base_token),
        abi=ERC20_TRANSFER_EVENT_ABI,
    )

    try:
        events = base_contract.events.Transfer.get_logs(
            from_block=from_block,
            to_block=latest,
            argument_filters={
                "from": Web3.to_checksum_address(addrs.comet_usdc),
            },
        )
        for evt in events:
            recipient = evt["args"]["to"]
            if recipient != ZERO:
                borrowers.add(recipient)
    except Exception:
        logger.debug(
            "Failed to scan base-token Transfer events on Compound V3 / %s", chain_key
        )

    logger.info(
        "Discovered %d potential borrowers on Compound V3 / %s",
        len(borrowers), chain_key,
    )
    return borrowers


# ---------------------------------------------------------------------------
# Health factor computation
# ---------------------------------------------------------------------------

def get_account_data(chain_key: str, user: str) -> CompoundAccountData | None:
    """
    Compute a synthetic health factor for a Compound V3 borrower.

    HF = sum(collateral_i_value * liquidateCollateralFactor_i) / borrow_value

    Returns None if the user has no debt.
    """
    _, comet, _ = _get_comet(chain_key)
    user_addr = Web3.to_checksum_address(user)

    try:
        borrow_balance = comet.functions.borrowBalanceOf(user_addr).call()
    except Exception:
        return None

    if borrow_balance == 0:
        return None

    # Get base token price for debt valuation
    base_price_feed = comet.functions.baseTokenPriceFeed().call()
    base_price = comet.functions.getPrice(base_price_feed).call() / 1e8  # 8 decimals

    # USDC has 6 decimals
    debt_usd = (borrow_balance / 1e6) * base_price

    asset_infos = _get_asset_infos(chain_key)
    weighted_collateral = 0.0
    raw_collateral_usd = 0.0

    for info in asset_infos:
        try:
            col_balance = comet.functions.collateralBalanceOf(
                user_addr, Web3.to_checksum_address(info.asset)
            ).call()
        except Exception:
            continue

        if col_balance == 0:
            continue

        price = comet.functions.getPrice(
            Web3.to_checksum_address(info.price_feed)
        ).call() / 1e8

        value_usd = (col_balance / info.scale) * price
        raw_collateral_usd += value_usd
        weighted_collateral += value_usd * info.liquidate_collateral_factor

    if debt_usd == 0:
        return None

    health_factor = weighted_collateral / debt_usd

    return CompoundAccountData(
        chain=chain_key,
        protocol="compound_v3",
        user=user,
        total_collateral_usd=raw_collateral_usd,
        total_debt_usd=debt_usd,
        health_factor=health_factor,
    )


def get_at_risk_accounts(
    chain_key: str,
    config: MonitorConfig,
) -> list[CompoundAccountData]:
    """Scan for Compound V3 borrowers approaching liquidation."""
    borrowers = discover_borrowers(chain_key, lookback_blocks=config.history_blocks)
    at_risk: list[CompoundAccountData] = []

    for user in borrowers:
        account = get_account_data(chain_key, user)
        if account is None:
            continue
        if account.health_factor < config.health_factor_threshold:
            at_risk.append(account)

    at_risk.sort(key=lambda a: a.health_factor)
    logger.info(
        "Found %d at-risk accounts on Compound V3 / %s (threshold %.2f)",
        len(at_risk), chain_key, config.health_factor_threshold,
    )
    return at_risk


# ---------------------------------------------------------------------------
# Historical liquidation events (AbsorbCollateral)
# ---------------------------------------------------------------------------

def get_liquidation_events(
    chain_key: str, lookback_blocks: int = 50_000
) -> list[CompoundLiquidationEvent]:
    """Fetch recent AbsorbCollateral events from the Comet contract."""
    w3, _, addrs = _get_comet(chain_key)

    comet = w3.eth.contract(
        address=Web3.to_checksum_address(addrs.comet_usdc),
        abi=COMPOUND_V3_COMET_ABI + COMPOUND_V3_ABSORB_EVENT_ABI,
    )

    latest = w3.eth.block_number
    from_block = max(0, latest - lookback_blocks)

    events: list[CompoundLiquidationEvent] = []
    try:
        raw = comet.events.AbsorbCollateral.get_logs(
            from_block=from_block, to_block=latest,
        )
        for evt in raw:
            events.append(
                CompoundLiquidationEvent(
                    chain=chain_key,
                    block_number=evt["blockNumber"],
                    tx_hash=evt["transactionHash"].hex(),
                    absorber=evt["args"]["absorber"],
                    borrower=evt["args"]["borrower"],
                    asset=evt["args"]["asset"],
                    collateral_absorbed=evt["args"]["collateralAbsorbed"],
                    usd_value=evt["args"]["usdValue"],
                )
            )
    except Exception:
        logger.exception("Failed to fetch AbsorbCollateral events on %s", chain_key)

    logger.info("Found %d liquidation events on Compound V3 / %s", len(events), chain_key)
    return events
