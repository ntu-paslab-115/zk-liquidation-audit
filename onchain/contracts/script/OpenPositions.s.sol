// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {console} from "forge-std/Script.sol";
import {Roles} from "./Roles.sol";
import {MockOracle} from "../src/MockOracle.sol";
import {MockUSDC} from "../src/MockUSDC.sol";
import {PerpMarket} from "../src/PerpMarket.sol";

contract OpenPositions is Roles {
    uint256 internal constant MINT_CHUNK = 256;

    function _n() internal view returns (uint256) {
        return vm.envOr("N", uint256(1024));
    }

    function _seed() internal view returns (uint256) {
        return vm.envOr("SEED", uint256(42));
    }

    function _market() internal view returns (PerpMarket) {
        return PerpMarket(_deployment("market"));
    }

    function fund() external {
        uint256 n = _n();
        uint256 seed = _seed();
        MockUSDC usdc = _market().usdc();
        for (uint256 start = 0; start < n; start += MINT_CHUNK) {
            uint256 m = n - start < MINT_CHUNK ? n - start : MINT_CHUNK;
            address[] memory to = new address[](m);
            uint256[] memory amt = new uint256[](m);
            for (uint256 j = 0; j < m; j++) {
                uint256 i = start + j;
                (uint256 collateral,,) = _params(seed, i);
                uint256 extraBps = uint256(keccak256(abi.encode(seed, "wallet", i))) % 5001;
                to[j] = vm.addr(_userKey(i));
                amt[j] = collateral + collateral * extraBps / 10_000;
            }
            vm.broadcast(_adminKey());
            usdc.mintBatch(to, amt);
        }
        console.log("funded users:", n);
    }

    function openRange(uint256 start, uint256 count) external {
        uint256 seed = _seed();
        uint256 stepBps = vm.envOr("STEP_BPS", uint256(40));
        uint256 minPrice = vm.envOr("MIN_PRICE", uint256(2940e6));
        uint256 maxPrice = vm.envOr("MAX_PRICE", uint256(3060e6));
        PerpMarket market = _market();
        MockOracle oracle = market.oracle();
        uint256 price = oracle.price();
        uint256 end = start + count;
        if (end > _n()) end = _n();

        for (uint256 i = start; i < end; i++) {
            price = _step(price, uint256(keccak256(abi.encode(seed, "price", i))), stepBps, minPrice, maxPrice);
            vm.broadcast(_adminKey());
            oracle.setPrice(price);
            _keeperSweep(market, i);
            _openOne(seed, i, price, market);
        }
        console.log("opened users", start, "to", end - 1);
    }

    function _keeperSweep(PerpMarket market, uint256 upTo) internal {
        uint256 skipId = _skipId();
        for (uint256 id = 0; id < upTo; id++) {
            if (id == skipId || !market.isLiquidatable(id)) continue;
            vm.broadcast(_keeperKey());
            market.liquidate(id);
        }
    }

    function _openOne(uint256 seed, uint256 i, uint256 price, PerpMarket market) internal {
        (uint256 collateral, uint256 leverage, bool isLong) = _params(seed, i);
        uint256 size = collateral * leverage * 1e6 / price;
        uint256 userKey = _userKey(i);
        (uint256 deadline, uint8 v, bytes32 r, bytes32 s) = _signPermit(market, userKey, collateral);
        vm.broadcast(userKey);
        market.openPositionWithPermit(collateral, size, isLong, deadline, v, r, s);
    }

    function _signPermit(PerpMarket market, uint256 userKey, uint256 value)
        internal
        view
        returns (uint256 deadline, uint8 v, bytes32 r, bytes32 s)
    {
        MockUSDC usdc = market.usdc();
        address user = vm.addr(userKey);
        deadline = block.timestamp + 1 days;
        bytes32 structHash =
            keccak256(abi.encode(usdc.PERMIT_TYPEHASH(), user, address(market), value, usdc.nonces(user), deadline));
        bytes32 digest = keccak256(abi.encodePacked("\x19\x01", usdc.DOMAIN_SEPARATOR(), structHash));
        (v, r, s) = vm.sign(userKey, digest);
    }

    function _params(uint256 seed, uint256 i)
        internal
        pure
        returns (uint256 collateral, uint256 leverage, bool isLong)
    {
        uint256 r = uint256(keccak256(abi.encode(seed, i)));
        collateral = (100 + (r % 9901)) * 1e6;
        leverage = 2 + ((r >> 64) % 14);
        isLong = ((r >> 128) & 1) == 1;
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
