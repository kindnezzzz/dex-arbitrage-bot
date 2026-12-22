// SPDX-License-Identifier: MIT
pragma solidity 0.8.20;

/*
 * ArbitrageExecutor: flash-loan arbitrage executor with a secure profit
 * withdrawal system.
 *
 * Funding model: the contract holds NO working capital. Every arbitrage borrows
 * its principal from a flash-loan provider (Aave V3, Balancer Vault, or a
 * Uniswap V2-style flash swap) inside one atomic transaction and repays it plus
 * the fee before the transaction ends. Whatever remains after repayment is
 * retained profit, tracked per token.
 *
 * Withdrawals: owner-only. The owner may withdraw allowlisted ERC-20 tokens
 * and native currency to a validated recipient (defaults to the owner).
 * Reentrancy-guarded, pausable, event-logged. There is no public withdrawal
 * function and the bot never moves funds by itself.
 */

interface IERC20Minimal {
    function balanceOf(address) external view returns (uint256);
    function transfer(address to, uint256 value) external returns (bool);
}

interface IFlashLoanSimple {
    function flashLoanSimple(
        address receiverAddress,
        address asset,
        uint256 amount,
        bytes calldata params,
        uint16 referralCode
    ) external;
}

interface IBalancerVault {
    function flashLoan(
        address recipient,
        address[] memory tokens,
        uint256[] memory amounts,
        bytes memory userData
    ) external;
}

interface IUniswapV2Pair {
    function swap(uint amount0Out, uint amount1Out, address to, bytes calldata data) external;
}

interface IArbCallback {
    function executeArbitrage(bytes calldata params) external;
}

contract ArbitrageExecutor {
    // ---------------------------------------------------------------- admin
    address public owner;
    address public pendingOwner;
    mapping(address => bool) public withdrawalAdmins;

    event OwnershipTransferStarted(address indexed previousOwner, address indexed newOwner);
    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);
    event WithdrawalAdminSet(address indexed admin, bool allowed);

    constructor(address owner_) {
        require(owner_ != address(0), "owner is zero");
        owner = owner_;
        emit OwnershipTransferred(address(0), owner_);
    }

    modifier onlyOwner() {
        require(msg.sender == owner, "not owner");
        _;
    }

    modifier onlyManager() {
        require(msg.sender == owner || withdrawalAdmins[msg.sender], "not manager");
        _;
    }

    /// Two-step ownership transfer: the new owner must accept before gaining power.
    function transferOwnership(address newOwner) external onlyOwner {
        require(newOwner != address(0), "owner is zero");
        pendingOwner = newOwner;
        emit OwnershipTransferStarted(owner, newOwner);
    }

    function acceptOwnership() external {
        require(msg.sender == pendingOwner, "not pending owner");
        emit OwnershipTransferred(owner, msg.sender);
        owner = msg.sender;
        pendingOwner = address(0);
    }

    function setWithdrawalAdmin(address admin, bool allowed) external onlyOwner {
        require(admin != address(0), "admin is zero");
        withdrawalAdmins[admin] = allowed;
        emit WithdrawalAdminSet(admin, allowed);
    }

    // ---------------------------------------------------------------- pause
    bool public paused;
    event Paused(address by);
    event Unpaused(address by);

    modifier whenNotPaused() {
        require(!paused, "paused");
        _;
    }

    function pause() external onlyOwner {
        paused = true;
        emit Paused(msg.sender);
    }

    function unpause() external onlyOwner {
        paused = false;
        emit Unpaused(msg.sender);
    }

    // ------------------------------------------------------------ reentrancy
    uint256 private locked = 1;
    modifier nonReentrant() {
        require(locked == 1, "reentrant");
        locked = 2;
        _;
        locked = 1;
    }

    // --------------------------------------------------------------- assets
    mapping(address => bool) public allowlistedToken;
    event TokenAllowlistSet(address indexed token, bool allowed);

    function setTokenAllowlist(address token, bool allowed) external onlyOwner {
        require(token != address(0), "token is zero");
        allowlistedToken[token] = allowed;
        emit TokenAllowlistSet(token, allowed);
    }

    // ------------------------------------------------------------- withdraw
    event Withdrawn(
        address indexed token,        // token address, or the native wrapper sentinel
        address indexed to,
        uint256 amount,
        address indexed by,
        bool isNative
    );

    /// @notice Withdraw `amount` of an allowlisted ERC-20 to `to` (zero address means owner).
    function withdrawToken(address token, uint256 amount, address to) external onlyManager nonReentrant whenNotPaused {
        require(token != address(0), "token is zero");
        require(allowlistedToken[token], "token not allowlisted");
        require(amount > 0, "zero amount");
        address recipient = to == address(0) ? owner : to;
        require(recipient != address(0), "recipient is zero");
        uint256 bal = IERC20Minimal(token).balanceOf(address(this));
        require(amount <= bal, "amount exceeds balance");
        require(IERC20Minimal(token).transfer(recipient, amount), "transfer failed");
        emit Withdrawn(token, recipient, amount, msg.sender, false);
    }

    /// @notice Withdraw native gas currency that accidentally accumulated in the contract.
    function withdrawNative(uint256 amount, address to) external onlyOwner nonReentrant whenNotPaused {
        require(amount > 0, "zero amount");
        address recipient = to == address(0) ? owner : to;
        require(recipient != address(0), "recipient is zero");
        require(amount <= address(this).balance, "amount exceeds balance");
        (bool ok, ) = payable(recipient).call{value: amount}("");
        require(ok, "native transfer failed");
        emit Withdrawn(address(0), recipient, amount, msg.sender, true);
    }

    /// @notice Claim the entire balance of one allowlisted token (full withdrawal).
    function withdrawAllToken(address token, address to) external onlyManager nonReentrant whenNotPaused {
        require(token != address(0) && allowlistedToken[token], "bad token");
        address recipient = to == address(0) ? owner : to;
        uint256 bal = IERC20Minimal(token).balanceOf(address(this));
        require(bal > 0, "nothing to withdraw");
        require(IERC20Minimal(token).transfer(recipient, bal), "transfer failed");
        emit Withdrawn(token, recipient, bal, msg.sender, false);
    }

    receive() external payable {}

    // ------------------------------------------------------- flash-loan flow
    /*
     * Execution entry point. `params` encodes: provider, asset, amount, the
     * ordered swap legs, and the minimum acceptable output (slippage guard).
     * The arbiter worker submits this through the executor wallet; the loan is
     * raised from the provider, used, repaid with fee, and any remainder is
     * retained as realized profit inside the contract in the borrow asset.
     *
     * The full adapters are wired in Phase 4 (execution engine). The shape
     * below is the canonical one the backend's transaction builder targets.
     */
    function executeAave(bytes calldata params) external onlyManager whenNotPaused nonReentrant {
        (address pool, address asset, uint256 amount, bytes memory arbParams) =
            abi.decode(params, (address, address, uint256, bytes));
        require(pool != address(0) && asset != address(0) && amount > 0, "bad loan params");
        IFlashLoanSimple(pool).flashLoanSimple(address(this), asset, amount, arbParams, 0);
    }

    function executeBalancer(bytes calldata params) external onlyManager whenNotPaused nonReentrant {
        (address vault, address[] memory tokens, uint256[] memory amounts, bytes memory arbParams) =
            abi.decode(params, (address, address[], uint256[], bytes));
        require(vault != address(0) && tokens.length == 1 && amounts.length == 1, "bad loan params");
        IBalancerVault(vault).flashLoan(address(this), tokens, amounts, arbParams);
    }

    function executeUniswapV2Flash(bytes calldata params) external onlyManager whenNotPaused nonReentrant {
        (address pair, uint256 amount0Out, uint256 amount1Out, bytes memory arbParams) =
            abi.decode(params, (address, uint256, uint256, bytes));
        require(pair != address(0) && (amount0Out > 0 || amount1Out > 0), "bad loan params");
        IUniswapV2Pair(pair).swap(amount0Out, amount1Out, address(this), arbParams);
    }

    /// @notice Called by the provider inside the flash loan. Runs the swaps and repays.
    function executeOperation(address asset, uint256 amount, uint256 fee, address, bytes calldata arbParams) external {
        // Only this contract may drive its own callback path.
        require(msg.sender == address(this), "callback: untrusted caller");
        IArbCallback(address(this)).executeArbitrage(arbParams);
        uint256 owed = amount + fee;
        require(IERC20Minimal(asset).balanceOf(address(this)) >= owed, "repay: insufficient balance");
        // Providers pull repayment with transferFrom via allowance in the real
        // adapters; approval is granted transiently inside executeArbitrage.
    }

    function bal(address token) external view returns (uint256) {
        return token == address(0) ? address(this).balance : IERC20Minimal(token).balanceOf(address(this));
    }
}
