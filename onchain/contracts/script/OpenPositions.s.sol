// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console} from "forge-std/Script.sol";
import {MockOracle} from "../src/MockOracle.sol";
import {PerpMarket} from "../src/PerpMarket.sol";

contract OpenPositions is Script {
    function run() external {
        uint256 pk = vm.envUint("PRIVATE_KEY");
        uint256 n = vm.envOr("N", uint256(1024));
        uint256 seed = vm.envOr("SEED", uint256(42));
        uint256 batch = vm.envOr("BATCH", uint256(8));
        uint256 stepBps = vm.envOr("STEP_BPS", uint256(300));
        uint256 minPrice = vm.envOr("MIN_PRICE", uint256(2500e6));
        uint256 maxPrice = vm.envOr("MAX_PRICE", uint256(3500e6));
        uint256 endPrice = vm.envOr("END_PRICE", uint256(3000e6));

        PerpMarket market = PerpMarket(vm.parseJsonAddress(vm.readFile("deployments/local.json"), ".market"));
        MockOracle oracle = market.oracle();
        uint256 price = oracle.price();
        uint256 lo = type(uint256).max;
        uint256 hi;

        vm.startBroadcast(pk);
        for (uint256 i = 0; i < n; i++) {
            if (i % batch == 0) {
                price = _step(price, uint256(keccak256(abi.encode(seed, "price", i))), stepBps, minPrice, maxPrice);
                oracle.setPrice(price);
            }
            if (price < lo) lo = price;
            if (price > hi) hi = price;

            uint256 r = uint256(keccak256(abi.encode(seed, i)));
            uint256 collateralUsd = 100 + (r % 9901);
            uint256 leverage = 2 + ((r >> 64) % 14);
            bool isLong = ((r >> 128) & 1) == 1;

            uint256 collateral = collateralUsd * 1e6;
            uint256 size = collateral * leverage * 1e6 / price;
            market.openPosition(collateral, size, isLong);
        }
        oracle.setPrice(endPrice);
        vm.stopBroadcast();

        console.log("opened positions:", n);
        console.log("entry price min :", lo);
        console.log("entry price max :", hi);
        console.log("price now       :", endPrice);
    }

    function _step(uint256 price, uint256 r, uint256 stepBps, uint256 minPrice, uint256 maxPrice)
        internal
        pure
        returns (uint256)
    {
        uint256 move = price * (r % (stepBps + 1)) / 10_000;
        bool up = ((r >> 128) & 1) == 1;
        if (up && price + move > maxPrice) up = false;
        if (!up && price < minPrice + move) up = true;
        return up ? price + move : price - move;
    }
}
