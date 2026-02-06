"""
Main scanner that orchestrates multi-chain, multi-protocol monitoring.

Provides a single entry point to scan all configured chains and protocols,
returning unified data structures for the dashboard.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from config.settings import AAVE_V3, CHAINS, COMPOUND_V3, DEFAULT_MONITOR_CONFIG, MonitorConfig
from monitor.profit_calculator import (
    ProfitEstimate,
    estimate_aave_profit,
    estimate_compound_profit,
)
from protocols.aave_v3 import (
    AaveAccountData,
    AaveLiquidationEvent,
    get_at_risk_accounts as aave_at_risk,
    get_liquidation_events as aave_liq_events,
)
from protocols.compound_v3 import (
    CompoundAccountData,
    CompoundLiquidationEvent,
    get_at_risk_accounts as compound_at_risk,
    get_liquidation_events as compound_liq_events,
)

logger = logging.getLogger(__name__)


@dataclass
class ScanResult:
    """Aggregated result of a full multi-chain scan."""
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    scan_duration_seconds: float = 0.0

    # At-risk positions with profit estimates
    opportunities: list[ProfitEstimate] = field(default_factory=list)

    # Historical events (raw, for the dashboard to format)
    aave_liquidations: list[AaveLiquidationEvent] = field(default_factory=list)
    compound_liquidations: list[CompoundLiquidationEvent] = field(default_factory=list)

    # Per-protocol account counts
    protocol_stats: dict[str, dict] = field(default_factory=dict)


def scan_all(
    chains: list[str] | None = None,
    config: MonitorConfig | None = None,
    include_history: bool = True,
) -> ScanResult:
    """
    Run a full scan across all chains and protocols.

    Args:
        chains: List of chain keys to scan (default: all configured chains)
        config: Monitoring parameters (default: DEFAULT_MONITOR_CONFIG)
        include_history: Whether to also fetch historical liquidation events

    Returns:
        A ScanResult with all opportunities and events.
    """
    if config is None:
        config = DEFAULT_MONITOR_CONFIG
    if chains is None:
        chains = list(CHAINS.keys())

    result = ScanResult()
    start = time.monotonic()

    for chain_key in chains:
        logger.info("=== Scanning %s ===", chain_key)

        # --- Aave V3 ---
        if chain_key in AAVE_V3:
            _scan_aave(chain_key, config, result, include_history)

        # --- Compound V3 ---
        if chain_key in COMPOUND_V3:
            _scan_compound(chain_key, config, result, include_history)

    # Sort all opportunities by net profit (highest first)
    result.opportunities.sort(key=lambda o: o.net_profit_usd, reverse=True)

    result.scan_duration_seconds = time.monotonic() - start
    logger.info(
        "Scan complete: %d opportunities found in %.1fs",
        len(result.opportunities), result.scan_duration_seconds,
    )
    return result


def _scan_aave(
    chain_key: str,
    config: MonitorConfig,
    result: ScanResult,
    include_history: bool,
) -> None:
    """Scan Aave V3 on a single chain."""
    try:
        at_risk = aave_at_risk(chain_key, config)
    except Exception:
        logger.exception("Aave V3 scan failed on %s", chain_key)
        at_risk = []

    for account in at_risk:
        estimate = estimate_aave_profit(account)
        if estimate.net_profit_usd >= config.min_profit_usd:
            result.opportunities.append(estimate)

    _update_stats(result, chain_key, "aave_v3", len(at_risk))

    if include_history:
        try:
            events = aave_liq_events(chain_key, lookback_blocks=config.history_blocks)
            result.aave_liquidations.extend(events)
        except Exception:
            logger.exception("Aave V3 history fetch failed on %s", chain_key)


def _scan_compound(
    chain_key: str,
    config: MonitorConfig,
    result: ScanResult,
    include_history: bool,
) -> None:
    """Scan Compound V3 on a single chain."""
    try:
        at_risk = compound_at_risk(chain_key, config)
    except Exception:
        logger.exception("Compound V3 scan failed on %s", chain_key)
        at_risk = []

    for account in at_risk:
        estimate = estimate_compound_profit(account)
        if estimate.net_profit_usd >= config.min_profit_usd:
            result.opportunities.append(estimate)

    _update_stats(result, chain_key, "compound_v3", len(at_risk))

    if include_history:
        try:
            events = compound_liq_events(chain_key, lookback_blocks=config.history_blocks)
            result.compound_liquidations.extend(events)
        except Exception:
            logger.exception("Compound V3 history fetch failed on %s", chain_key)


def _update_stats(
    result: ScanResult,
    chain_key: str,
    protocol: str,
    at_risk_count: int,
) -> None:
    key = f"{chain_key}/{protocol}"
    result.protocol_stats[key] = {
        "chain": chain_key,
        "protocol": protocol,
        "at_risk_count": at_risk_count,
    }
