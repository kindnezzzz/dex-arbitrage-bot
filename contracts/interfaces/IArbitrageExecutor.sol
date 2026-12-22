// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

interface IArbitrageExecutor {
    struct RouteLeg {
        address adapter;    // IDexAdapter contract
        address tokenIn;
        address tokenOut;
        uint256 minAmountOut;
        bytes routeData;
    }

    struct ExecutionRequest {
        address provider;   // IFlashLoanProvider contract
        address asset;      // borrow asset
        uint256 amount;     // borrow amount
        uint256 minProfit;  // minimum realized profit, in `asset` units
        RouteLeg[] legs;
    }

    /// Execute one flash-loan arbitrage atomically. Reverts unless the loan
    /// repays and realized profit >= minProfit.
    function execute(ExecutionRequest calldata request) external;
}
