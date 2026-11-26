// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {console} from "forge-std/Script.sol";
import {Roles} from "./Roles.sol";
import {PerpMarket} from "../src/PerpMarket.sol";
import {MockUSDC} from "../src/MockUSDC.sol";

contract Keeper is Roles {
    function run() external {
        uint256 skipId = _skipId();
        PerpMarket market = PerpMarket(_deployment("market"));
        MockUSDC usdc = market.usdc();
        address keeper = vm.addr(_keeperKey());
        uint256 n = market.positionsLength();
        uint256 balanceBefore = usdc.balanceOf(keeper);
        uint256 badDebtBefore = market.totalBadDebt();

        uint256 liquidated;
        bool skipped;
        vm.startBroadcast(_keeperKey());
        for (uint256 id = 0; id < n; id++) {
            if (!market.isLiquidatable(id)) continue;
            if (id == skipId) {
                skipped = true;
                continue;
            }
            market.liquidate(id);
            liquidated++;
        }
        vm.stopBroadcast();

        console.log("liquidated:", liquidated);
        console.log("keeper earned (USDC*1e6):", usdc.balanceOf(keeper) - balanceBefore);
        console.log("new bad debt (USDC*1e6):", market.totalBadDebt() - badDebtBefore);
        if (skipped) console.log("deliberately skipped id:", skipId);
        else if (skipId != type(uint256).max) console.log("SKIP_ID was healthy, nothing skipped:", skipId);
        console.log("open after keeper:", market.openCount());
    }
}
