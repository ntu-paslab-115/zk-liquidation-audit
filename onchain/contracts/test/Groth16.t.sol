// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test, console} from "forge-std/Test.sol";
import {AuditRegistry} from "../src/AuditRegistry.sol";
import {Verifier} from "../src/Verifier.sol";
import {GnarkVerifierAdapter} from "../src/GnarkVerifierAdapter.sol";

contract Groth16Test is Test {
    AuditRegistry reg;
    GnarkVerifierAdapter adapter;
    Verifier gnark;
    string normal;

    struct P {
        uint256 root;
        uint256 price;
        uint256 blockNumber;
        bytes proof;
    }

    function setUp() public {
        gnark = new Verifier();
        adapter = new GnarkVerifierAdapter(gnark);
        reg = new AuditRegistry(adapter, address(this), 12);
        normal = vm.readFile("test/fixtures/proofs_normal.json");
        vm.roll(1000);
    }

    function load(string memory json, uint256 i) internal pure returns (P memory p) {
        string memory k = string.concat(".proofs[", vm.toString(i), "]");
        p.root = vm.parseJsonUint(json, string.concat(k, ".root"));
        p.price = vm.parseJsonUint(json, string.concat(k, ".price"));
        p.blockNumber = vm.parseJsonUint(json, string.concat(k, ".block_number"));
        p.proof = vm.parseJsonBytes(json, string.concat(k, ".proof"));
    }

    function test_AllNormalEpochsVerify() public {
        for (uint256 i = 0; i < 41; i++) {
            P memory p = load(normal, i);
            reg.commitSnapshot(i + 1, p.root, p.price, p.blockNumber);
            reg.submitAudit(i + 1, p.proof);
            assertEq(uint256(reg.statusOf(i + 1)), uint256(AuditRegistry.Status.Verified));
        }
    }

    function test_SkipRunProofsAlsoVerify() public {
        string memory skip = vm.readFile("test/fixtures/proofs_skip.json");
        for (uint256 i = 0; i < 31; i++) {
            P memory p = load(skip, i);
            reg.commitSnapshot(i + 1, p.root, p.price, p.blockNumber);
            reg.submitAudit(i + 1, p.proof);
        }
        assertEq(uint256(reg.statusOf(31)), uint256(AuditRegistry.Status.Verified));
    }

    function expectReject(uint256 root, uint256 price, uint256 blockNumber, bytes memory proof) internal {
        reg.commitSnapshot(1, root, price, blockNumber);
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.InvalidProof.selector, 1));
        reg.submitAudit(1, proof);
    }

    function test_RejectAllZeroProof() public {
        P memory p = load(normal, 32);
        expectReject(p.root, p.price, p.blockNumber, new bytes(256));
    }

    function test_RejectTamperedProof() public {
        P memory p = load(normal, 32);
        p.proof[100] = bytes1(uint8(p.proof[100]) ^ 1);
        expectReject(p.root, p.price, p.blockNumber, p.proof);
    }

    function test_RejectWrongPrice() public {
        P memory p = load(normal, 32);
        expectReject(p.root, p.price - 1, p.blockNumber, p.proof);
    }

    function test_RejectWrongRoot() public {
        P memory p = load(normal, 32);
        expectReject(p.root ^ 1, p.price, p.blockNumber, p.proof);
    }

    function test_RejectWrongBlock() public {
        P memory p = load(normal, 32);
        expectReject(p.root, p.price, p.blockNumber + 1, p.proof);
    }

    function test_RejectProofFromOtherEpoch() public {
        P memory p33 = load(normal, 32);
        P memory p1 = load(normal, 0);
        expectReject(p33.root, p33.price, p33.blockNumber, p1.proof);
    }

    function test_RejectWrongLength() public {
        P memory p = load(normal, 32);
        bytes memory shortProof = new bytes(255);
        for (uint256 i = 0; i < 255; i++) {
            shortProof[i] = p.proof[i];
        }
        expectReject(p.root, p.price, p.blockNumber, shortProof);
    }

    function test_RejectReplay() public {
        P memory p = load(normal, 32);
        reg.commitSnapshot(1, p.root, p.price, p.blockNumber);
        reg.submitAudit(1, p.proof);
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.NotCommitted.selector, 1));
        reg.submitAudit(1, p.proof);
    }

    function test_GasGroth16() public {
        P memory p = load(normal, 32);
        uint256[8] memory pp = abi.decode(p.proof, (uint256[8]));
        uint256[3] memory inputs = [p.root, p.price, p.blockNumber];

        uint256 g = gasleft();
        gnark.verifyProof(pp, inputs);
        uint256 gVerifier = g - gasleft();

        g = gasleft();
        assertTrue(adapter.verifyProof(p.proof, inputs));
        uint256 gAdapter = g - gasleft();

        reg.commitSnapshot(1, p.root, p.price, p.blockNumber);
        g = gasleft();
        reg.submitAudit(1, p.proof);
        uint256 gSubmit = g - gasleft();

        console.log("gnark Verifier.verifyProof gas = %d", gVerifier);
        console.log("adapter.verifyProof gas        = %d", gAdapter);
        console.log("submitAudit gas                = %d", gSubmit);
        string memory csv = string.concat(
            "item,gas\n",
            "Verifier.verifyProof,",
            vm.toString(gVerifier),
            "\n",
            "GnarkVerifierAdapter.verifyProof,",
            vm.toString(gAdapter),
            "\n",
            "AuditRegistry.submitAudit,",
            vm.toString(gSubmit),
            "\n"
        );
        vm.writeFile("data/gas_groth16.csv", csv);
    }
}
