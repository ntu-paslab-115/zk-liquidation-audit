// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script} from "forge-std/Script.sol";

abstract contract Roles is Script {
    uint32 internal constant USER_OFFSET = 10;

    function _mnemonic() internal view returns (string memory) {
        return vm.envOr("MNEMONIC", string("test test test test test test test test test test test junk"));
    }

    function _key(uint32 index) internal view returns (uint256) {
        return vm.deriveKey(_mnemonic(), index);
    }

    function _adminKey() internal view returns (uint256) {
        return _key(0);
    }

    function _sequencerKey() internal view returns (uint256) {
        return _key(1);
    }

    function _keeperKey() internal view returns (uint256) {
        return _key(2);
    }

    function _auditorKey() internal view returns (uint256) {
        return _key(3);
    }

    function _userKey(uint256 i) internal view returns (uint256) {
        return _key(USER_OFFSET + uint32(i));
    }

    function _skipId() internal view returns (uint256) {
        string memory s = vm.envOr("SKIP_ID", string(""));
        if (bytes(s).length == 0 || keccak256(bytes(s)) == keccak256("auto")) return type(uint256).max;
        return vm.parseUint(s);
    }

    function _deployment(string memory name) internal view returns (address) {
        return vm.parseJsonAddress(vm.readFile("deployments/local.json"), string.concat(".", name));
    }
}
