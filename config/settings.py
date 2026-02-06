"""
Configuration for the DeFi Liquidation Monitor.

Edit RPC endpoints and protocol addresses here. Public RPC endpoints are
provided as defaults; replace with your own (Alchemy / Infura / etc.) for
production reliability and higher rate limits.
"""

from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
# Chain definitions
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ChainConfig:
    chain_id: int
    name: str
    rpc_url: str
    explorer_url: str
    native_token: str
    # Average block time in seconds (used for log-range estimation)
    block_time: float


CHAINS: dict[str, ChainConfig] = {
    "arbitrum": ChainConfig(
        chain_id=42161,
        name="Arbitrum One",
        rpc_url="https://arb1.arbitrum.io/rpc",
        explorer_url="https://arbiscan.io",
        native_token="ETH",
        block_time=0.25,
    ),
    "optimism": ChainConfig(
        chain_id=10,
        name="Optimism",
        rpc_url="https://mainnet.optimism.io",
        explorer_url="https://optimistic.etherscan.io",
        native_token="ETH",
        block_time=2.0,
    ),
    "base": ChainConfig(
        chain_id=8453,
        name="Base",
        rpc_url="https://mainnet.base.org",
        explorer_url="https://basescan.org",
        native_token="ETH",
        block_time=2.0,
    ),
}


# ---------------------------------------------------------------------------
# Protocol contract addresses (per chain)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AaveV3Addresses:
    pool: str
    pool_data_provider: str
    oracle: str
    ui_pool_data_provider: str  # useful for batch reads


@dataclass(frozen=True)
class CompoundV3Addresses:
    """Compound V3 (Comet) markets — each market has its own Comet proxy."""
    comet_usdc: str  # USDC market
    comet_rewards: str


# Aave V3 addresses per chain
AAVE_V3: dict[str, AaveV3Addresses] = {
    "arbitrum": AaveV3Addresses(
        pool="0x794a61358D6845594F94dc1DB02A252b5b4814aD",
        pool_data_provider="0x69FA688f1Dc47d4B5d8029D5a35FB7a548310654",
        oracle="0xb56c2F0B653B2e0b10C9b928C8580Ac5Df02C7C7",
        ui_pool_data_provider="0x145dE30c929a065582da84Cf96F88460dB9745A7",
    ),
    "optimism": AaveV3Addresses(
        pool="0x794a61358D6845594F94dc1DB02A252b5b4814aD",
        pool_data_provider="0x69FA688f1Dc47d4B5d8029D5a35FB7a548310654",
        oracle="0xD81eb3728a631871a7eBBaD631b5f424909f0c77",
        ui_pool_data_provider="0xbd83DdBE37fc91923d59C8c1E0bDe0CccCa332d5",
    ),
    "base": AaveV3Addresses(
        pool="0xA238Dd80C259a72e81d7e4664a9801593F98d1c5",
        pool_data_provider="0x2d8A3C5677189723C4cB8873CfC9C8976FDF38Ac",
        oracle="0x2Cc0Fc26eD4563A5ce5e8bdcfe1A2878676Ae156",
        ui_pool_data_provider="0x174446a6741300cD2E7C1b1A636Fee99c8F83502",
    ),
}

COMPOUND_V3: dict[str, CompoundV3Addresses] = {
    "arbitrum": CompoundV3Addresses(
        comet_usdc="0xA5EDBDD9646f8dFF606d7448e414884C7d905dCA",
        comet_rewards="0x88730d254A2f7e6AC8388c3198aFd694bA9f7fae",
    ),
    "optimism": CompoundV3Addresses(
        comet_usdc="0x2e44e174f7D53F0212823acC11C01A11d58c5bCB",
        comet_rewards="0x443EA0340cb75a160F31A440722dec7b5bc3C2E9",
    ),
    "base": CompoundV3Addresses(
        comet_usdc="0xb125E6687d4313864e53df431d5425969c15Eb2F",
        comet_rewards="0x123964802e6ABabBE1Bc9547D72Ef1B69B00A6b1",
    ),
}


# ---------------------------------------------------------------------------
# Monitoring parameters
# ---------------------------------------------------------------------------

@dataclass
class MonitorConfig:
    # Health factor threshold – accounts below this are "at risk"
    health_factor_threshold: float = 1.05
    # How many at-risk positions to display
    top_n: int = 20
    # Polling interval in seconds
    poll_interval: int = 30
    # How far back (in blocks) to scan for liquidation events
    history_blocks: int = 50_000
    # Minimum profit (in USD) to consider a liquidation "interesting"
    min_profit_usd: float = 1.0
    # Gas price multiplier for conservative estimates
    gas_price_multiplier: float = 1.2


DEFAULT_MONITOR_CONFIG = MonitorConfig()


# ---------------------------------------------------------------------------
# Token metadata helpers
# ---------------------------------------------------------------------------

# Common stablecoin decimals used for display purposes
TOKEN_DECIMALS: dict[str, int] = {
    "USDC": 6,
    "USDT": 6,
    "DAI": 18,
    "WETH": 18,
    "WBTC": 8,
    "ARB": 18,
    "OP": 18,
    "LINK": 18,
    "UNI": 18,
}
