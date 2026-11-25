// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {MockOracle} from "../src/MockOracle.sol";
import {PerpMarket} from "../src/PerpMarket.sol";

contract PerpMarketTest is Test {
    MockOracle oracle;
    PerpMarket market;

    uint256 constant USD = 1e6;
    uint256 constant ETH = 1e6;

    address alice = makeAddr("alice");
    address keeper = makeAddr("keeper");

    function setUp() public {
        oracle = new MockOracle(3000 * USD);
        market = new PerpMarket(oracle, 500, 1000);
    }

    function test_OracleOnlyOwner() public {
        vm.prank(alice);
        vm.expectRevert(MockOracle.NotOwner.selector);
        oracle.setPrice(1);
    }

    function test_OracleEmitsEvent() public {
        vm.expectEmit(address(oracle));
        emit MockOracle.PriceUpdated(3000 * USD, 2500 * USD, block.number);
        oracle.setPrice(2500 * USD);
        assertEq(oracle.price(), 2500 * USD);
    }

    function test_OpenPosition() public {
        vm.prank(alice);
        uint256 id = market.openPosition(300 * USD, 1 * ETH, true);
        assertEq(id, 0);
        assertEq(market.openCount(), 1);
        PerpMarket.Position memory p = market.getPosition(0);
        assertEq(p.owner, alice);
        assertEq(p.entryPrice, 3000 * USD);
        assertTrue(p.open);
        assertFalse(market.isLiquidatable(0));
    }

    function test_RevertWhen_ZeroAmount() public {
        vm.expectRevert(PerpMarket.ZeroAmount.selector);
        market.openPosition(0, 1 * ETH, true);
    }

    function test_RevertWhen_TooMuchLeverage() public {
        vm.expectRevert(PerpMarket.UnhealthyAtOpen.selector);
        market.openPosition(100 * USD, 1 * ETH, true);
    }

    function test_LongBoundary() public {
        market.openPosition(300 * USD, 1 * ETH, true);
        oracle.setPrice(2843 * USD);
        assertFalse(market.isLiquidatable(0), "2843 should be healthy");
        oracle.setPrice(2842 * USD);
        assertTrue(market.isLiquidatable(0), "2842 should be liquidatable");
    }

    function test_ShortBoundary() public {
        market.openPosition(300 * USD, 1 * ETH, false);
        oracle.setPrice(3142 * USD);
        assertFalse(market.isLiquidatable(0), "3142 should be healthy");
        oracle.setPrice(3143 * USD);
        assertTrue(market.isLiquidatable(0), "3143 should be liquidatable");
    }

    function test_NegativeEquity() public {
        market.openPosition(300 * USD, 1 * ETH, true);
        oracle.setPrice(1000 * USD);
        assertTrue(market.isLiquidatable(0));
        assertLt(market.equityScaled(0, 1000 * USD), 0);
    }

    function test_Liquidate() public {
        market.openPosition(300 * USD, 1 * ETH, true);
        oracle.setPrice(2800 * USD);

        vm.prank(keeper);
        market.liquidate(0);

        assertFalse(market.getPosition(0).open);
        assertEq(market.openCount(), 0);
        assertEq(market.rewards(keeper), 30 * USD);
        assertFalse(market.isLiquidatable(0));
    }

    function test_RevertWhen_LiquidateHealthy() public {
        market.openPosition(300 * USD, 1 * ETH, true);
        vm.expectRevert(abi.encodeWithSelector(PerpMarket.NotLiquidatable.selector, 0));
        market.liquidate(0);
    }

    function test_RevertWhen_LiquidateTwice() public {
        market.openPosition(300 * USD, 1 * ETH, true);
        oracle.setPrice(2800 * USD);
        market.liquidate(0);
        vm.expectRevert(abi.encodeWithSelector(PerpMarket.NotLiquidatable.selector, 0));
        market.liquidate(0);
    }

    function test_RevertWhen_BadId() public {
        vm.expectRevert(abi.encodeWithSelector(PerpMarket.BadId.selector, 7));
        market.isLiquidatable(7);
    }

    function test_ScanAllCountsUnhealthy() public {
        market.openPosition(300 * USD, 1 * ETH, true);
        market.openPosition(1000 * USD, 1 * ETH, true);
        market.openPosition(300 * USD, 1 * ETH, false);
        oracle.setPrice(2800 * USD);
        assertEq(market.scanAll(), 1);
        market.liquidate(0);
        assertEq(market.scanAll(), 0);
    }

    function testFuzz_HealthMatchesReference(uint64 collateralUsd, uint64 sizeMilli, bool isLong, uint32 newPriceUsd)
        public
    {
        uint256 collateral = bound(collateralUsd, 1, 1_000_000) * USD;
        uint256 size = bound(sizeMilli, 1, 1_000_000) * 1e3;
        uint256 newPrice = bound(newPriceUsd, 1, 100_000) * USD;

        int256 eq0 = int256(collateral * 1e6);
        if (uint256(eq0) * 10_000 < 500 * size * 3000 * USD) return;

        market.openPosition(collateral, size, isLong);
        oracle.setPrice(newPrice);

        int256 pnl = int256(size) * (int256(newPrice) - int256(3000 * USD));
        if (!isLong) pnl = -pnl;
        int256 eq = int256(collateral * 1e6) + pnl;
        bool healthy = eq >= 0 && uint256(eq) * 10_000 >= 500 * size * newPrice;

        assertEq(market.isLiquidatable(0), !healthy);
    }
}
