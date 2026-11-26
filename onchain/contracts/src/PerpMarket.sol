// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {MockOracle} from "./MockOracle.sol";
import {MockUSDC} from "./MockUSDC.sol";

contract PerpMarket {
    struct Position {
        address owner;
        uint128 collateral;
        uint128 size;
        uint128 entryPrice;
        bool isLong;
        bool open;
    }

    uint256 public constant SCALE = 1e6;
    uint256 public constant BPS = 10_000;

    MockOracle public immutable oracle;
    MockUSDC public immutable usdc;
    uint256 public immutable mmrBps;
    uint256 public immutable rewardBps;

    Position[] internal positions;
    uint256 public openCount;
    uint256 public totalBadDebt;

    event PositionOpened(
        uint256 indexed id, address indexed owner, uint256 collateral, uint256 size, bool isLong, uint256 entryPrice
    );
    event PositionClosed(uint256 indexed id, address indexed owner, uint256 price, uint256 payout);
    event Liquidated(uint256 indexed id, address indexed keeper, uint256 price, uint256 reward);
    event BadDebt(uint256 indexed id, uint256 amount);

    error ZeroAmount();
    error UnhealthyAtOpen();
    error NotLiquidatable(uint256 id);
    error BadId(uint256 id);
    error NotOwner(uint256 id);
    error NotOpen(uint256 id);
    error UnhealthyCannotClose(uint256 id);
    error InsufficientLiquidity();

    constructor(MockOracle oracle_, MockUSDC usdc_, uint256 mmrBps_, uint256 rewardBps_) {
        require(mmrBps_ > 0 && mmrBps_ < BPS, "mmr");
        require(rewardBps_ <= BPS, "reward");
        oracle = oracle_;
        usdc = usdc_;
        mmrBps = mmrBps_;
        rewardBps = rewardBps_;
    }

    function openPosition(uint256 collateral, uint256 size, bool isLong) external returns (uint256 id) {
        return _open(collateral, size, isLong);
    }

    function openPositionWithPermit(
        uint256 collateral,
        uint256 size,
        bool isLong,
        uint256 deadline,
        uint8 v,
        bytes32 r,
        bytes32 s
    ) external returns (uint256 id) {
        usdc.permit(msg.sender, address(this), collateral, deadline, v, r, s);
        return _open(collateral, size, isLong);
    }

    function _open(uint256 collateral, uint256 size, bool isLong) internal returns (uint256 id) {
        if (collateral == 0 || size == 0) revert ZeroAmount();
        require(collateral <= type(uint128).max && size <= type(uint128).max, "too large");
        uint256 price = oracle.price();
        require(price <= type(uint128).max, "price too large");
        if (!_healthy(collateral, size, price, isLong, price)) revert UnhealthyAtOpen();

        usdc.transferFrom(msg.sender, address(this), collateral);

        id = positions.length;
        positions.push(
            Position({
                owner: msg.sender,
                collateral: uint128(collateral),
                size: uint128(size),
                entryPrice: uint128(price),
                isLong: isLong,
                open: true
            })
        );
        openCount++;
        emit PositionOpened(id, msg.sender, collateral, size, isLong, price);
    }

    function closePosition(uint256 id) external returns (uint256 payout) {
        if (id >= positions.length) revert BadId(id);
        Position storage p = positions[id];
        if (p.owner != msg.sender) revert NotOwner(id);
        if (!p.open) revert NotOpen(id);
        uint256 price = oracle.price();
        if (!_healthy(p.collateral, p.size, p.entryPrice, p.isLong, price)) revert UnhealthyCannotClose(id);

        payout = uint256(_equityScaled(p.collateral, p.size, p.entryPrice, p.isLong, price)) / SCALE;
        if (usdc.balanceOf(address(this)) < payout) revert InsufficientLiquidity();

        p.open = false;
        openCount--;
        usdc.transfer(msg.sender, payout);
        emit PositionClosed(id, msg.sender, price, payout);
    }

    function positionsLength() external view returns (uint256) {
        return positions.length;
    }

    function getPosition(uint256 id) external view returns (Position memory) {
        if (id >= positions.length) revert BadId(id);
        return positions[id];
    }

    function isLiquidatable(uint256 id) public view returns (bool) {
        if (id >= positions.length) revert BadId(id);
        Position storage p = positions[id];
        if (!p.open) return false;
        return !_healthy(p.collateral, p.size, p.entryPrice, p.isLong, oracle.price());
    }

    function equityScaled(uint256 id, uint256 price) external view returns (int256) {
        Position storage p = positions[id];
        return _equityScaled(p.collateral, p.size, p.entryPrice, p.isLong, price);
    }

    function liquidate(uint256 id) external {
        if (!isLiquidatable(id)) revert NotLiquidatable(id);
        Position storage p = positions[id];
        uint256 price = oracle.price();
        int256 eq = _equityScaled(p.collateral, p.size, p.entryPrice, p.isLong, price);

        p.open = false;
        openCount--;

        uint256 reward = uint256(p.collateral) * rewardBps / BPS;
        uint256 left = eq > 0 ? uint256(eq) / SCALE : 0;
        if (reward > left) reward = left;
        if (reward > 0) usdc.transfer(msg.sender, reward);
        emit Liquidated(id, msg.sender, price, reward);

        if (eq < 0) {
            uint256 debt = (uint256(-eq) + SCALE - 1) / SCALE;
            totalBadDebt += debt;
            emit BadDebt(id, debt);
        }
    }

    function scanAll() external view returns (uint256 unhealthy) {
        uint256 price = oracle.price();
        uint256 n = positions.length;
        for (uint256 i = 0; i < n; i++) {
            Position storage p = positions[i];
            if (p.open && !_healthy(p.collateral, p.size, p.entryPrice, p.isLong, price)) {
                unhealthy++;
            }
        }
    }

    function _equityScaled(uint256 collateral, uint256 size, uint256 entryPrice, bool isLong, uint256 price)
        internal
        pure
        returns (int256)
    {
        int256 pnl = int256(size) * (int256(price) - int256(entryPrice));
        if (!isLong) pnl = -pnl;
        return int256(collateral * SCALE) + pnl;
    }

    function _healthy(uint256 collateral, uint256 size, uint256 entryPrice, bool isLong, uint256 price)
        internal
        view
        returns (bool)
    {
        int256 eq = _equityScaled(collateral, size, entryPrice, isLong, price);
        if (eq < 0) return false;
        return uint256(eq) * BPS >= mmrBps * size * price;
    }
}
