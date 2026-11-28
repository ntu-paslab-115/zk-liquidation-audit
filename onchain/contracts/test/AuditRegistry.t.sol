// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {AuditRegistry} from "../src/AuditRegistry.sol";
import {MockVerifier} from "../src/MockVerifier.sol";

contract AuditRegistryTest is Test {
    MockVerifier verifier;
    AuditRegistry registry;

    address sequencer = makeAddr("sequencer");
    address anyone = makeAddr("anyone");

    uint256 constant ROOT = 0x1234;
    uint256 constant PRICE = 2700e6;
    uint256 constant DEADLINE = 100;

    function setUp() public {
        vm.roll(1000);
        verifier = new MockVerifier();
        registry = new AuditRegistry(verifier, sequencer, DEADLINE);
    }

    function _commit(uint256 epoch) internal {
        vm.prank(sequencer);
        registry.commitSnapshot(epoch, ROOT, PRICE, block.number - 1);
    }

    function test_Commit() public {
        _commit(1);
        (uint256 root, uint256 price, uint256 bn, uint256 deadline, AuditRegistry.Status st) = registry.snapshots(1);
        assertEq(root, ROOT);
        assertEq(price, PRICE);
        assertEq(bn, 999);
        assertEq(deadline, 1000 + DEADLINE);
        assertEq(uint256(st), uint256(AuditRegistry.Status.Committed));
    }

    function test_RevertWhen_CommitNotSequencer() public {
        vm.prank(anyone);
        vm.expectRevert(AuditRegistry.NotSequencer.selector);
        registry.commitSnapshot(1, ROOT, PRICE, 999);
    }

    function test_RevertWhen_CommitTwice() public {
        _commit(1);
        vm.prank(sequencer);
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.EpochExists.selector, 1));
        registry.commitSnapshot(1, ROOT, PRICE, 999);
    }

    function test_RevertWhen_RootOutOfField() public {
        uint256 big = registry.SNARK_SCALAR_FIELD();
        vm.prank(sequencer);
        vm.expectRevert(AuditRegistry.FieldOverflow.selector);
        registry.commitSnapshot(1, big, PRICE, 999);
    }

    function test_RevertWhen_FutureBlock() public {
        vm.prank(sequencer);
        vm.expectRevert(AuditRegistry.FutureBlock.selector);
        registry.commitSnapshot(1, ROOT, PRICE, 1001);
    }

    function test_SubmitAudit() public {
        _commit(1);
        vm.prank(anyone);
        registry.submitAudit(1, hex"00");
        assertEq(uint256(registry.statusOf(1)), uint256(AuditRegistry.Status.Verified));
    }

    function test_SubmitPassesInputsInOrder() public {
        _commit(1);
        uint256[3] memory expected = [ROOT, PRICE, uint256(999)];
        vm.expectCall(address(verifier), abi.encodeCall(MockVerifier.verifyProof, (hex"abcd", expected)));
        registry.submitAudit(1, hex"abcd");
    }

    function test_RevertWhen_InvalidProof() public {
        _commit(1);
        verifier.setResult(false);
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.InvalidProof.selector, 1));
        registry.submitAudit(1, hex"00");
        verifier.setResult(true);
        registry.submitAudit(1, hex"00");
        assertEq(uint256(registry.statusOf(1)), uint256(AuditRegistry.Status.Verified));
    }

    function test_RevertWhen_Replay() public {
        _commit(1);
        registry.submitAudit(1, hex"00");
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.NotCommitted.selector, 1));
        registry.submitAudit(1, hex"00");
    }

    function test_RevertWhen_SubmitUncommitted() public {
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.NotCommitted.selector, 5));
        registry.submitAudit(5, hex"00");
    }

    function test_RevertWhen_SubmitAfterDeadline() public {
        _commit(1);
        vm.roll(block.number + DEADLINE + 1);
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.DeadlinePassed.selector, 1));
        registry.submitAudit(1, hex"00");
    }

    function test_SubmitAtDeadlineBlock() public {
        _commit(1);
        vm.roll(block.number + DEADLINE);
        registry.submitAudit(1, hex"00");
    }

    function test_MarkUnhealthy() public {
        _commit(1);
        vm.roll(block.number + DEADLINE + 1);
        vm.prank(anyone);
        registry.markUnhealthy(1);
        assertEq(uint256(registry.statusOf(1)), uint256(AuditRegistry.Status.Unhealthy));
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.NotCommitted.selector, 1));
        registry.submitAudit(1, hex"00");
    }

    function test_RevertWhen_MarkBeforeDeadline() public {
        _commit(1);
        vm.roll(block.number + DEADLINE);
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.DeadlineNotPassed.selector, 1));
        registry.markUnhealthy(1);
    }

    function test_RevertWhen_MarkVerified() public {
        _commit(1);
        registry.submitAudit(1, hex"00");
        vm.roll(block.number + DEADLINE + 1);
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.NotCommitted.selector, 1));
        registry.markUnhealthy(1);
    }
}
