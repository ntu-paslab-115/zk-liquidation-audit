// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {MockOracle} from "../src/MockOracle.sol";
import {PerpMarket} from "../src/PerpMarket.sol";
import {MockUSDC} from "../src/MockUSDC.sol";

contract PerpMarketTest is Test {
    MockOracle oracle;
    MockUSDC usdc;
    PerpMarket market;

    uint256 constant USD = 1e6;
    uint256 constant ETH = 1e6;

    address alice = makeAddr("alice");
    address bob = makeAddr("bob");
    address keeper = makeAddr("keeper");

    uint256 constant LIQUIDITY = 1_000_000 * USD;

    function setUp() public {
        oracle = new MockOracle(3000 * USD);
        usdc = new MockUSDC();
        market = new PerpMarket(oracle, usdc, 500, 1000);
        usdc.mint(address(market), LIQUIDITY);
        _fund(address(this));
        _fund(alice);
        _fund(bob);
    }

    function _fund(address who) internal {
        usdc.mint(who, 1e9 * USD);
        vm.prank(who);
        usdc.approve(address(market), type(uint256).max);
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
        assertEq(usdc.balanceOf(keeper), 30 * USD);
        assertEq(market.totalBadDebt(), 0);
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

    function test_OpenTransfersCollateral() public {
        uint256 before = usdc.balanceOf(alice);
        vm.prank(alice);
        market.openPosition(300 * USD, 1 * ETH, true);
        assertEq(usdc.balanceOf(alice), before - 300 * USD);
        assertEq(usdc.balanceOf(address(market)), LIQUIDITY + 300 * USD);
    }

    function test_RevertWhen_NoApproval() public {
        address carol = makeAddr("carol");
        usdc.mint(carol, 1000 * USD);
        vm.prank(carol);
        vm.expectRevert(MockUSDC.InsufficientAllowance.selector);
        market.openPosition(300 * USD, 1 * ETH, true);
    }

    function test_ClosePositionWithProfit() public {
        vm.prank(alice);
        market.openPosition(300 * USD, 1 * ETH, true);
        oracle.setPrice(3100 * USD);
        uint256 before = usdc.balanceOf(alice);
        vm.prank(alice);
        uint256 payout = market.closePosition(0);
        assertEq(payout, 400 * USD);
        assertEq(usdc.balanceOf(alice), before + 400 * USD);
        assertFalse(market.getPosition(0).open);
        assertEq(market.openCount(), 0);
    }

    function test_ClosePositionWithLoss() public {
        vm.prank(alice);
        market.openPosition(300 * USD, 1 * ETH, true);
        oracle.setPrice(2900 * USD);
        vm.prank(alice);
        assertEq(market.closePosition(0), 200 * USD);
    }

    function test_RevertWhen_CloseNotOwner() public {
        vm.prank(alice);
        market.openPosition(300 * USD, 1 * ETH, true);
        vm.prank(bob);
        vm.expectRevert(abi.encodeWithSelector(PerpMarket.NotOwner.selector, 0));
        market.closePosition(0);
    }

    function test_RevertWhen_CloseUnhealthy() public {
        vm.prank(alice);
        market.openPosition(300 * USD, 1 * ETH, true);
        oracle.setPrice(2800 * USD);
        vm.prank(alice);
        vm.expectRevert(abi.encodeWithSelector(PerpMarket.UnhealthyCannotClose.selector, 0));
        market.closePosition(0);
    }

    function test_RevertWhen_CloseTwice() public {
        vm.prank(alice);
        market.openPosition(300 * USD, 1 * ETH, true);
        vm.startPrank(alice);
        market.closePosition(0);
        vm.expectRevert(abi.encodeWithSelector(PerpMarket.NotOpen.selector, 0));
        market.closePosition(0);
        vm.stopPrank();
    }

    function test_ClosedPositionNotLiquidatable() public {
        vm.prank(alice);
        market.openPosition(300 * USD, 1 * ETH, true);
        vm.prank(alice);
        market.closePosition(0);
        oracle.setPrice(1000 * USD);
        assertFalse(market.isLiquidatable(0));
    }

    function test_RevertWhen_InsufficientLiquidity() public {
        PerpMarket empty = new PerpMarket(oracle, usdc, 500, 1000);
        vm.prank(alice);
        usdc.approve(address(empty), type(uint256).max);
        vm.prank(alice);
        empty.openPosition(300 * USD, 1 * ETH, true);
        oracle.setPrice(10_000 * USD);
        vm.prank(alice);
        vm.expectRevert(PerpMarket.InsufficientLiquidity.selector);
        empty.closePosition(0);
    }

    function test_BadDebtWhenLiquidatedTooLate() public {
        market.openPosition(300 * USD, 1 * ETH, true);
        oracle.setPrice(2500 * USD);
        vm.expectEmit(address(market));
        emit PerpMarket.BadDebt(0, 200 * USD);
        vm.prank(keeper);
        market.liquidate(0);
        assertEq(market.totalBadDebt(), 200 * USD);
        assertEq(usdc.balanceOf(keeper), 0);
    }

    function _permitSig(uint256 key, address owner_, uint256 value, uint256 deadline)
        internal
        view
        returns (uint8 v, bytes32 r, bytes32 s)
    {
        bytes32 structHash = keccak256(
            abi.encode(usdc.PERMIT_TYPEHASH(), owner_, address(market), value, usdc.nonces(owner_), deadline)
        );
        return vm.sign(key, keccak256(abi.encodePacked("\x19\x01", usdc.DOMAIN_SEPARATOR(), structHash)));
    }

    function test_OpenWithPermit() public {
        (address dave, uint256 daveKey) = makeAddrAndKey("dave");
        usdc.mint(dave, 300 * USD);
        uint256 deadline = block.timestamp + 1 hours;
        (uint8 v, bytes32 r, bytes32 s) = _permitSig(daveKey, dave, 300 * USD, deadline);
        vm.prank(dave);
        market.openPositionWithPermit(300 * USD, 1 * ETH, true, deadline, v, r, s);
        assertEq(market.getPosition(0).owner, dave);
        assertEq(usdc.balanceOf(dave), 0);
        assertEq(usdc.nonces(dave), 1);
    }

    function test_RevertWhen_PermitSignedByOther() public {
        (address dave,) = makeAddrAndKey("dave");
        (, uint256 eveKey) = makeAddrAndKey("eve");
        usdc.mint(dave, 300 * USD);
        uint256 deadline = block.timestamp + 1 hours;
        (uint8 v, bytes32 r, bytes32 s) = _permitSig(eveKey, dave, 300 * USD, deadline);
        vm.prank(dave);
        vm.expectRevert(MockUSDC.InvalidSignature.selector);
        market.openPositionWithPermit(300 * USD, 1 * ETH, true, deadline, v, r, s);
    }

    function test_RevertWhen_PermitExpired() public {
        (address dave, uint256 daveKey) = makeAddrAndKey("dave");
        usdc.mint(dave, 300 * USD);
        uint256 deadline = block.timestamp + 1 hours;
        (uint8 v, bytes32 r, bytes32 s) = _permitSig(daveKey, dave, 300 * USD, deadline);
        vm.warp(deadline + 1);
        vm.prank(dave);
        vm.expectRevert(MockUSDC.PermitExpired.selector);
        market.openPositionWithPermit(300 * USD, 1 * ETH, true, deadline, v, r, s);
    }

    function test_RewardCappedByRemainingEquity() public {
        market.openPosition(300 * USD, 1 * ETH, true);
        oracle.setPrice(2720 * USD);
        vm.prank(keeper);
        market.liquidate(0);
        assertEq(usdc.balanceOf(keeper), 20 * USD);
        assertEq(market.totalBadDebt(), 0);
    }

    function test_GradualCrashNoBadDebt() public {
        market.openPosition(200 * USD, 1 * ETH, true);
        market.openPosition(200 * USD, 1 * ETH, false);
        uint256 price = 3000 * USD;
        for (uint256 k = 0; k < 11; k++) {
            price = price * 99 / 100;
            oracle.setPrice(price);
            if (market.isLiquidatable(0)) market.liquidate(0);
        }
        price = 3000 * USD;
        oracle.setPrice(price);
        for (uint256 k = 0; k < 11; k++) {
            price = price * 101 / 100;
            oracle.setPrice(price);
            if (market.isLiquidatable(1)) market.liquidate(1);
        }
        assertFalse(market.getPosition(0).open);
        assertFalse(market.getPosition(1).open);
        assertEq(market.totalBadDebt(), 0);
    }
}
