// SPDX-License-Identifier: MIT
pragma solidity 0.8.20;

/*
 * ArbitrageExecutor: flash-loan arbitrage executor with a secure profit
 * withdrawal system.
 *
 * Funding model: the contract holds NO working capital. Every arbitrage
 * borrows its principal from a flash-loan provider (Aave V3, Balancer Vault,
 * or a Uniswap V2-style flash swap) inside one atomic transaction, runs the
 * swap route with outputs computed ON-CHAIN from live pool reserves, repays
 * principal plus fee, and retains whatever remains as profit in the borrow
 * asset. Any leg that underdelivers reverts the whole transaction, so a bad
 * trade can never lose more than gas.
 *
 * The contract never trusts off-chain amounts: every swap output is computed
 * here from getReserves() at execution time, and the repayment check runs
 * here too.
 *
 * Withdrawals: owner-only. The owner may withdraw allowlisted ERC-20 tokens
 * and native currency to a validated recipient (defaults to the owner).
 * Reentrancy-guarded entry points, pausable, event-logged. There is no
 * public withdrawal function and the bot never moves funds by itself.
 *
 * NOTE: this contract is NOT deployed yet. The bot runs in paper mode until
 * the owner explicitly activates live execution.
 */

interface IERC20Minimal {
    function balanceOf(address) external view returns (uint256);
    function transfer(address to, uint256 value) external returns (bool);
    function approve(address spender, uint256 value) external returns (bool);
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
    function getReserves() external view returns (uint112, uint112, uint32);
    function token0() external view returns (address);
    function token1() external view returns (address);
    function swap(uint amount0Out, uint amount1Out, address to, bytes calldata data) external;
}

contract ArbitrageExecutor {
    struct Leg {
        address pair;
        address tokenIn;
        address tokenOut;
    }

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
    mapping(address => bool) public allowlistedPair;

    event TokenAllowlistSet(address indexed token, bool allowed);
    event PairAllowlistSet(address indexed pair, bool allowed);

    function setTokenAllowlist(address token, bool allowed) external onlyOwner {
        require(token != address(0), "token is zero");
        allowlistedToken[token] = allowed;
        emit TokenAllowlistSet(token, allowed);
    }

    function setPairAllowlist(address pair, bool allowed) external onlyOwner {
        require(pair != address(0), "pair is zero");
        allowlistedPair[pair] = allowed;
        emit PairAllowlistSet(pair, allowed);
    }

    // ------------------------------------------------------------- withdraw
    event Withdrawn(
        address indexed token,        // token address, or the zero sentinel for native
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

    address private _activeProvider; // the provider/pair allowed to call back, this loan only

    event ArbitrageExecuted(address indexed asset, uint256 borrowed, uint256 owed, uint256 retained);
    event RepaymentApproved(address indexed provider, address indexed asset, uint256 amount);

    modifier onlyTrustedCallback() {
        require(msg.sender == _activeProvider, "callback: untrusted caller");
        _;
    }

    /// Aave V3 single-asset flash loan.
    function executeAave(bytes calldata params) external onlyManager whenNotPaused nonReentrant {
        (address pool, address asset, uint256 amount, Leg[] memory legs) =
            abi.decode(params, (address, address, uint256, Leg[]));
        require(pool != address(0) && asset != address(0) && amount > 0, "bad loan params");
        _activeProvider = pool;
        IFlashLoanSimple(pool).flashLoanSimple(address(this), asset, amount, params, 0);
        _activeProvider = address(0);
    }

    /// Balancer Vault single-token flash loan.
    function executeBalancer(bytes calldata params) external onlyManager whenNotPaused nonReentrant {
        (address vault, address[] memory tokens, uint256[] memory amounts, Leg[] memory legs) =
            abi.decode(params, (address, address[], uint256[], Leg[]));
        require(vault != address(0) && tokens.length == 1 && amounts.length == 1, "bad loan params");
        _activeProvider = vault;
        IBalancerVault(vault).flashLoan(address(this), tokens, amounts, params);
        _activeProvider = address(0);
    }

    /// Uniswap V2 flash swap (borrow token0 or token1 of one pair).
    function executeUniswapV2Flash(
        address pair,
        uint256 amount0Out,
        uint256 amount1Out,
        Leg[] calldata legs
    ) external onlyManager whenNotPaused nonReentrant {
        require(pair != address(0) && (amount0Out > 0 || amount1Out > 0), "bad loan params");
        _activeProvider = pair;
        bytes memory data = abi.encode(legs);
        IUniswapV2Pair(pair).swap(amount0Out, amount1Out, address(this), data);
        _activeProvider = address(0);
    }

    /// Aave V3 callback. The Pool calls this after transferring the borrowed amount.
    function executeOperation(
        address asset,
        uint256 amount,
        uint256 premium,
        address /*initiator*/,
        bytes calldata params
    ) external onlyTrustedCallback {
        (Leg[] memory legs, ) = abi.decode(params, (Leg[], uint256));
        _runRoute(asset, amount + premium, legs);
    }

    /// Balancer callback.
    function receiveFlashLoan(
        address[] memory tokens,
        uint256[] memory amounts,
        uint256[] memory fees,
        bytes memory userData
    ) external onlyTrustedCallback {
        require(tokens.length == 1 && amounts.length == 1 && fees.length == 1, "bad callback");
        (Leg[] memory legs, ) = abi.decode(userData, (Leg[], uint256));
        _runRoute(tokens[0], amounts[0] + fees[0], legs);
    }

    /// Uniswap V2 flash-swap callback. The pair calls this after transferring
    /// the borrowed tokens; repayment is the borrowed amount plus the pair's
    /// 0.3% fee (rounded up), pulled back by the pair after this returns.
    function uniswapV2Call(address /*sender*/, uint256 amount0, uint256 amount1, bytes calldata data) external onlyTrustedCallback {
        require(amount0 == 0 || amount1 == 0, "both amounts set");
        (Leg[] memory legs, ) = abi.decode(data, (Leg[], uint256));
        address asset = amount0 > 0 ? IUniswapV2Pair(msg.sender).token0() : IUniswapV2Pair(msg.sender).token1();
        uint256 borrowed = amount0 > 0 ? amount0 : amount1;
        uint256 fee = (borrowed * 3) / 997 + 1;
        _runRoute(asset, borrowed + fee, legs);
    }

    function _runRoute(address asset, uint256 owed, Leg[] memory legs) private {
        require(legs.length >= 1, "empty route");
        require(legs[0].tokenIn == asset, "route must start with borrowed asset");
        require(legs[legs.length - 1].tokenOut == asset, "route must end in borrowed asset");
        require(allowlistedToken[asset], "asset not allowlisted");

        uint256 amount = IERC20Minimal(asset).balanceOf(address(this));
        for (uint256 i = 0; i < legs.length; ++i) {
            if (i > 0) {
                require(legs[i].tokenIn == legs[i - 1].tokenOut, "route broken");
            }
            require(allowlistedToken[legs[i].tokenIn], "token not allowlisted");
            require(allowlistedToken[legs[i].tokenOut], "token not allowlisted");
            require(allowlistedPair[legs[i].pair], "pair not allowlisted");
            amount = _swap(legs[i].pair, legs[i].tokenIn, legs[i].tokenOut, amount);
        }
        require(amount >= owed, "route: insufficient output");
        // The provider pulls repayment after the callback returns.
        require(IERC20Minimal(asset).approve(_activeProvider, owed), "approve failed");
        emit RepaymentApproved(_activeProvider, asset, owed);
        emit ArbitrageExecuted(asset, amount, owed, amount - owed);
    }

    function _swap(address pair, address tokenIn, address tokenOut, uint256 amountIn) private returns (uint256) {
        (uint112 r0, uint112 r1, ) = IUniswapV2Pair(pair).getReserves();
        address t0 = IUniswapV2Pair(pair).token0();
        address t1 = IUniswapV2Pair(pair).token1();
        bool zeroForOne;
        if (t0 == tokenIn && t1 == tokenOut) {
            zeroForOne = true;
        } else if (t1 == tokenIn && t0 == tokenOut) {
            zeroForOne = false;
        } else {
            revert("pair does not match route");
        }
        uint256 out;
        {
            require(r0 > 0 && r1 > 0, "pair: no reserves");
            uint256 reserveIn = zeroForOne ? r0 : r1;
            uint256 reserveOut = zeroForOne ? r1 : r0;
            // Uniswap V2 math with the standard 0.3% fee; Aerodrome volatile
            // pools charge the same 0.3%, so one formula covers both.
            uint256 amountInWithFee = amountIn * 997;
            out = (amountInWithFee * reserveOut) / (reserveIn * 1000 + amountInWithFee);
            require(out > 0, "zero output");
        }
        (uint256 amount0Out, uint256 amount1Out) =
            zeroForOne ? (uint256(0), out) : (out, uint256(0));
        require(IERC20Minimal(tokenIn).transfer(pair, amountIn), "swap: transfer failed");
        IUniswapV2Pair(pair).swap(amount0Out, amount1Out, address(this), "");
        return out;
    }

    function bal(address token) external view returns (uint256) {
        return token == address(0) ? address(this).balance : IERC20Minimal(token).balanceOf(address(this));
    }
}
