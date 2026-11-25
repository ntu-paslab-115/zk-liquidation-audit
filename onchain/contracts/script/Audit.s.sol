// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console} from "forge-std/Script.sol";
import {AuditRegistry} from "../src/AuditRegistry.sol";

contract Audit is Script {
    function _registry() internal view returns (AuditRegistry) {
        return AuditRegistry(vm.parseJsonAddress(vm.readFile("deployments/local.json"), ".registry"));
    }

    function commit(uint256 epoch, uint256 root) external {
        string memory snap = vm.readFile(vm.envOr("SNAPSHOT", string("data/accounts.json")));
        uint256 price = vm.parseUint(vm.parseJsonString(snap, ".price"));
        uint256 bn = vm.parseJsonUint(snap, ".block_number");
        vm.startBroadcast(vm.envUint("PRIVATE_KEY"));
        _registry().commitSnapshot(epoch, root, price, bn);
        vm.stopBroadcast();
        console.log("committed epoch", epoch);
        console.log("  price", price);
        console.log("  block", bn);
    }

    function submit(uint256 epoch, string calldata proofFile) external {
        bytes memory proof = vm.readFileBinary(proofFile);
        vm.startBroadcast(vm.envUint("PRIVATE_KEY"));
        _registry().submitAudit(epoch, proof);
        vm.stopBroadcast();
        console.log("submitted proof for epoch", epoch);
    }

    function mark(uint256 epoch) external {
        vm.startBroadcast(vm.envUint("PRIVATE_KEY"));
        _registry().markUnhealthy(epoch);
        vm.stopBroadcast();
        console.log("marked unhealthy epoch", epoch);
    }

    function status(uint256 epoch) external view {
        AuditRegistry.Status s = _registry().statusOf(epoch);
        string[4] memory names = ["None", "Committed", "Verified", "Unhealthy"];
        console.log("epoch", epoch, "status:", names[uint256(s)]);
    }
}
