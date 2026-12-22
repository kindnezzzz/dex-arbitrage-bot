// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// Provider-independent flash-loan interface used by ArbitrageExecutor.
/// Each protocol adapter implements this plus its own callback wiring.
interface IFlashLoanProvider {
    /// Borrow `amount` of `asset`, execute `data`, repay principal + premium.
    /// Reverts if the adapter cannot repay or validate the callback.
    function flashLoan(address asset, uint256 amount, bytes calldata data) external;

    /// Current premium in basis points, read live from the protocol.
    function premiumBps(address asset) external view returns (uint16);

    /// Live available liquidity for `asset` on the deploying network.
    function availableLiquidity(address asset) external view returns (uint256);
}
