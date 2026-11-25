// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console} from "forge-std/Script.sol";
import {PerpMarket} from "../src/PerpMarket.sol";

contract Keeper is Script {
    function run() external {
        uint256 pk = vm.envUint("PRIVATE_KEY");
        uint256 skipId = vm.envOr("SKIP_ID", type(uint256).max);
        PerpMarket market = PerpMarket(vm.parseJsonAddress(vm.readFile("deployments/local.json"), ".market"));
        uint256 n = market.positionsLength();

        uint256 liquidated;
        bool skipped;
        vm.startBroadcast(pk);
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
        if (skipped) console.log("deliberately skipped id:", skipId);
        else if (skipId != type(uint256).max) console.log("SKIP_ID was healthy, nothing skipped:", skipId);
        console.log("open after keeper:", market.openCount());
    }
}
