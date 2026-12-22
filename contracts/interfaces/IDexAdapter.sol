// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// DEX-agnostic swap interface. Every venue (Uniswap V2/V3, Aerodrome,
/// SushiSwap, Camelot, Curve, Balancer) adapts to this surface.
interface IDexAdapter {
    /// Swap exactly `amountIn` of `tokenIn` for at least `minAmountOut` of
    /// `tokenOut` through the adapter's venue. Reverts under min output.
    function swap(
        address tokenIn,
        address tokenOut,
        uint256 amountIn,
        uint256 minAmountOut,
        bytes calldata routeData
    ) external returns (uint256 amountOut);

    /// Expected output for `amountIn` at current pool state (view path for
    /// off-chain quoting parity).
    function quote(
        address tokenIn,
        address tokenOut,
        uint256 amountIn,
        bytes calldata routeData
    ) external view returns (uint256 amountOut, uint256 feeBps);
}
