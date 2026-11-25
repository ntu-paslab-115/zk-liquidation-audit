// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console} from "forge-std/Script.sol";
import {MockOracle} from "../src/MockOracle.sol";
import {PerpMarket} from "../src/PerpMarket.sol";
import {MockVerifier} from "../src/MockVerifier.sol";
import {AuditRegistry} from "../src/AuditRegistry.sol";

contract Deploy is Script {
    function run() external {
        uint256 pk = vm.envUint("PRIVATE_KEY");
        address deployer = vm.addr(pk);
        uint256 initialPrice = vm.envOr("INITIAL_PRICE", uint256(3000e6));
        uint256 mmrBps = vm.envOr("MMR_BPS", uint256(500));
        uint256 rewardBps = vm.envOr("REWARD_BPS", uint256(1000));
        uint256 deadlineBlocks = vm.envOr("DEADLINE_BLOCKS", uint256(20));

        vm.startBroadcast(pk);
        MockOracle oracle = new MockOracle(initialPrice);
        PerpMarket market = new PerpMarket(oracle, mmrBps, rewardBps);
        MockVerifier verifier = new MockVerifier();
        AuditRegistry registry = new AuditRegistry(verifier, deployer, deadlineBlocks);
        vm.stopBroadcast();

        string memory k = "deploy";
        vm.serializeAddress(k, "oracle", address(oracle));
        vm.serializeAddress(k, "market", address(market));
        vm.serializeAddress(k, "verifier", address(verifier));
        vm.serializeAddress(k, "sequencer", deployer);
        string memory json = vm.serializeAddress(k, "registry", address(registry));
        vm.writeJson(json, "deployments/local.json");

        console.log("oracle   ", address(oracle));
        console.log("market   ", address(market));
        console.log("verifier ", address(verifier));
        console.log("registry ", address(registry));
    }
}
