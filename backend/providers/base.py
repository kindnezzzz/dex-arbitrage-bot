"""Provider-independent flash-loan interface (IFlashLoanProvider).

Every adapter exposes the same surface; protocol-specific callbacks and
repayment logic stay inside each adapter. Fees are always read live from the
protocol, never hardcoded.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class BorrowCheck:
    supported: bool
    available_liquidity: float | None = None
    fee_bps: float | None = None
    reason: str = ""


@dataclass
class Quote:
    provider_slug: str
    borrow_asset: str
    borrow_amount: float
    fee_amount: float
    gas_estimate: int
    details: dict = field(default_factory=dict)


class IFlashLoanProvider(ABC):
    slug: str = ""

    @abstractmethod
    def is_available(self, network: str) -> bool:
        """True only if the latest live check supports it."""

    @abstractmethod
    def check_asset(self, network: str, asset: str) -> BorrowCheck:
        """Asset support, live liquidity and current fee for one network."""

    @abstractmethod
    def quote(self, network: str, asset: str, amount: float) -> Quote:
        """Build the flash-loan leg of a candidate transaction."""

    @abstractmethod
    def supports_multi_asset(self, network: str) -> bool:
        """Whether this provider can borrow several assets at once."""
