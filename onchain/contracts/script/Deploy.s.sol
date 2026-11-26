// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {console} from "forge-std/Script.sol";
import {Roles} from "./Roles.sol";
import {MockOracle} from "../src/MockOracle.sol";
import {MockUSDC} from "../src/MockUSDC.sol";
import {PerpMarket} from "../src/PerpMarket.sol";
import {MockVerifier} from "../src/MockVerifier.sol";
import {AuditRegistry} from "../src/AuditRegistry.sol";

contract Deploy is Roles {
    function run() external {
        uint256 initialPrice = vm.envOr("INITIAL_PRICE", uint256(3000e6));
        uint256 mmrBps = vm.envOr("MMR_BPS", uint256(500));
        uint256 rewardBps = vm.envOr("REWARD_BPS", uint256(1000));
        uint256 deadlineBlocks = vm.envOr("DEADLINE_BLOCKS", uint256(20));
        uint256 liquidity = vm.envOr("LIQUIDITY", uint256(5_000_000e6));
        address sequencer = vm.addr(_sequencerKey());

        vm.startBroadcast(_adminKey());
        MockOracle oracle = new MockOracle(initialPrice);
        MockUSDC usdc = new MockUSDC();
        PerpMarket market = new PerpMarket(oracle, usdc, mmrBps, rewardBps);
        usdc.mint(address(market), liquidity);
        MockVerifier verifier = new MockVerifier();
        AuditRegistry registry = new AuditRegistry(verifier, sequencer, deadlineBlocks);
        vm.stopBroadcast();

        string memory k = "deploy";
        vm.serializeAddress(k, "oracle", address(oracle));
        vm.serializeAddress(k, "usdc", address(usdc));
        vm.serializeAddress(k, "market", address(market));
        vm.serializeAddress(k, "verifier", address(verifier));
        vm.serializeAddress(k, "admin", vm.addr(_adminKey()));
        vm.serializeAddress(k, "sequencer", sequencer);
        vm.serializeAddress(k, "keeper", vm.addr(_keeperKey()));
        vm.serializeAddress(k, "auditor", vm.addr(_auditorKey()));
        string memory json = vm.serializeAddress(k, "registry", address(registry));
        vm.writeJson(json, "deployments/local.json");

        console.log("oracle   ", address(oracle));
        console.log("usdc     ", address(usdc));
        console.log("market   ", address(market));
        console.log("verifier ", address(verifier));
        console.log("registry ", address(registry));
    }
}
