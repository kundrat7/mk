"""
Liquidation profit calculator.

Estimates the potential profit from liquidating an at-risk position by
accounting for:
  - Liquidation bonus (the % extra collateral the liquidator receives)
  - Close factor (max % of debt that can be repaid in one liquidation)
  - Gas costs on the target L2
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from protocols.aave_v3 import AaveAccountData
from protocols.compound_v3 import CompoundAccountData
from protocols.web3_provider import get_eth_price_usd, get_gas_price_wei

logger = logging.getLogger(__name__)

# Aave V3 allows liquidating up to 100% of debt when HF < 0.95,
# otherwise up to 50%.
AAVE_CLOSE_FACTOR_FULL = 1.0
AAVE_CLOSE_FACTOR_HALF = 0.5
AAVE_FULL_LIQ_THRESHOLD = 0.95

# Default liquidation bonus when we can't fetch on-chain
DEFAULT_AAVE_LIQ_BONUS = 1.05  # 5%

# Compound V3 absorbs the entire position
COMPOUND_CLOSE_FACTOR = 1.0

# Gas estimates (conservative upper bounds for L2 execution)
AAVE_LIQUIDATION_GAS = 800_000
COMPOUND_ABSORB_GAS = 600_000


@dataclass
class ProfitEstimate:
    chain: str
    protocol: str
    user: str
    health_factor: float
    total_collateral_usd: float
    total_debt_usd: float
    # Liquidation economics
    liquidatable_debt_usd: float
    collateral_received_usd: float
    gross_profit_usd: float
    gas_cost_usd: float
    net_profit_usd: float
    profit_margin_pct: float


def estimate_aave_profit(
    account: AaveAccountData,
    liquidation_bonus: float = DEFAULT_AAVE_LIQ_BONUS,
) -> ProfitEstimate:
    """
    Estimate profit from liquidating an Aave V3 position.

    Profit = (collateral_received * bonus) - debt_repaid - gas_cost
    """
    # Determine close factor
    if account.health_factor < AAVE_FULL_LIQ_THRESHOLD:
        close_factor = AAVE_CLOSE_FACTOR_FULL
    else:
        close_factor = AAVE_CLOSE_FACTOR_HALF

    liquidatable_debt = account.total_debt_usd * close_factor
    collateral_received = liquidatable_debt * liquidation_bonus
    gross_profit = collateral_received - liquidatable_debt

    # Gas cost
    gas_cost_usd = _estimate_gas_cost_usd(account.chain, AAVE_LIQUIDATION_GAS)

    net_profit = gross_profit - gas_cost_usd
    margin = (net_profit / liquidatable_debt * 100) if liquidatable_debt > 0 else 0.0

    return ProfitEstimate(
        chain=account.chain,
        protocol=account.protocol,
        user=account.user,
        health_factor=account.health_factor,
        total_collateral_usd=account.total_collateral_usd,
        total_debt_usd=account.total_debt_usd,
        liquidatable_debt_usd=liquidatable_debt,
        collateral_received_usd=collateral_received,
        gross_profit_usd=gross_profit,
        gas_cost_usd=gas_cost_usd,
        net_profit_usd=net_profit,
        profit_margin_pct=margin,
    )


def estimate_compound_profit(
    account: CompoundAccountData,
) -> ProfitEstimate:
    """
    Estimate profit from absorbing a Compound V3 position.

    In Compound V3, the absorber triggers `absorb` and later can buy the
    seized collateral at a discount via `buyCollateral`. The discount is
    implicitly baked into the price curve. We approximate profit as a fixed
    percentage below the oracle price.
    """
    # Compound V3 absorption discount ≈ 5-10% depending on market conditions
    absorption_discount = 0.05

    liquidatable_debt = account.total_debt_usd * COMPOUND_CLOSE_FACTOR
    collateral_received = liquidatable_debt * (1 + absorption_discount)
    gross_profit = collateral_received - liquidatable_debt

    gas_cost_usd = _estimate_gas_cost_usd(account.chain, COMPOUND_ABSORB_GAS)

    net_profit = gross_profit - gas_cost_usd
    margin = (net_profit / liquidatable_debt * 100) if liquidatable_debt > 0 else 0.0

    return ProfitEstimate(
        chain=account.chain,
        protocol=account.protocol,
        user=account.user,
        health_factor=account.health_factor,
        total_collateral_usd=account.total_collateral_usd,
        total_debt_usd=account.total_debt_usd,
        liquidatable_debt_usd=liquidatable_debt,
        collateral_received_usd=collateral_received,
        gross_profit_usd=gross_profit,
        gas_cost_usd=gas_cost_usd,
        net_profit_usd=net_profit,
        profit_margin_pct=margin,
    )


def _estimate_gas_cost_usd(chain_key: str, gas_units: int) -> float:
    """Convert a gas estimate to USD using current gas price and ETH price."""
    try:
        gas_price_wei = get_gas_price_wei(chain_key)
        eth_price = get_eth_price_usd(chain_key)
        gas_cost_eth = (gas_units * gas_price_wei) / 1e18
        return gas_cost_eth * eth_price
    except Exception:
        logger.debug("Gas price estimation failed for %s, using fallback", chain_key)
        # Fallback: L2 gas is cheap, assume ~$0.10
        return 0.10
