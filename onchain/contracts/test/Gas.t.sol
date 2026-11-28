// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test, console} from "forge-std/Test.sol";
import {MockOracle} from "../src/MockOracle.sol";
import {PerpMarket} from "../src/PerpMarket.sol";
import {MockUSDC} from "../src/MockUSDC.sol";

contract GasBench is Test {
    MockOracle oracle;
    PerpMarket market;

    function setUp() public {
        oracle = new MockOracle(3000e6);
        MockUSDC usdc = new MockUSDC();
        market = new PerpMarket(oracle, usdc, 500, 1000);
        usdc.mint(address(this), type(uint128).max);
        usdc.approve(address(market), type(uint256).max);
    }

    function _open(uint256 from, uint256 to) internal {
        for (uint256 i = from; i < to; i++) {
            uint256 r = uint256(keccak256(abi.encode(uint256(42), i)));
            uint256 collateral = (100 + (r % 9901)) * 1e6;
            uint256 leverage = 2 + ((r >> 64) % 14);
            market.openPosition(collateral, collateral * leverage * 1e6 / 3000e6, ((r >> 128) & 1) == 1);
        }
    }

    function test_GasScanAll() public {
        uint256 maxK = vm.envOr("SCAN_MAX_K", uint256(12));
        string memory csv = "n,scanAll_gas,gas_per_account\n";
        uint256 opened;
        for (uint256 k = 4; k <= maxK; k++) {
            uint256 n = 1 << k;
            _open(opened, n);
            opened = n;
            vm.cool(address(market));
            vm.cool(address(oracle));
            uint256 g0 = gasleft();
            market.scanAll();
            uint256 used = g0 - gasleft();
            console.log("N=%d  scanAll gas=%d  per account=%d", n, used, used / n);
            csv = string.concat(csv, vm.toString(n), ",", vm.toString(used), ",", vm.toString(used / n), "\n");
        }
        vm.writeFile("data/gas_scan.csv", csv);
    }
}
