// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IVerifier} from "./IVerifier.sol";

contract AuditRegistry {
    enum Status {
        None,
        Committed,
        Verified,
        Unhealthy
    }

    struct Snapshot {
        uint256 root;
        uint256 price;
        uint256 blockNumber;
        uint256 deadline;
        Status status;
    }

    uint256 public constant SNARK_SCALAR_FIELD =
        21888242871839275222246405745257275088548364400416034343698204186575808495617;

    IVerifier public immutable verifier;
    address public immutable sequencer;
    uint256 public immutable deadlineBlocks;

    mapping(uint256 => Snapshot) public snapshots;

    event SnapshotCommitted(uint256 indexed epoch, uint256 root, uint256 price, uint256 blockNumber, uint256 deadline);
    event AuditVerified(uint256 indexed epoch, address indexed submitter);
    event MarkedUnhealthy(uint256 indexed epoch, address indexed caller);

    error NotSequencer();
    error EpochExists(uint256 epoch);
    error NotCommitted(uint256 epoch);
    error DeadlinePassed(uint256 epoch);
    error DeadlineNotPassed(uint256 epoch);
    error InvalidProof(uint256 epoch);
    error FieldOverflow();
    error FutureBlock();

    constructor(IVerifier verifier_, address sequencer_, uint256 deadlineBlocks_) {
        require(deadlineBlocks_ > 0, "deadline");
        require(address(verifier_) != address(0) && sequencer_ != address(0), "zero address");
        verifier = verifier_;
        sequencer = sequencer_;
        deadlineBlocks = deadlineBlocks_;
    }

    function commitSnapshot(uint256 epoch, uint256 root, uint256 price, uint256 blockNumber) external {
        if (msg.sender != sequencer) revert NotSequencer();
        if (snapshots[epoch].status != Status.None) revert EpochExists(epoch);
        if (root >= SNARK_SCALAR_FIELD || price >= SNARK_SCALAR_FIELD) revert FieldOverflow();
        if (blockNumber > block.number) revert FutureBlock();

        uint256 deadline = block.number + deadlineBlocks;
        snapshots[epoch] = Snapshot(root, price, blockNumber, deadline, Status.Committed);
        emit SnapshotCommitted(epoch, root, price, blockNumber, deadline);
    }

    function submitAudit(uint256 epoch, bytes calldata proof) external {
        Snapshot storage s = snapshots[epoch];
        if (s.status != Status.Committed) revert NotCommitted(epoch);
        if (block.number > s.deadline) revert DeadlinePassed(epoch);

        uint256[3] memory inputs = [s.root, s.price, s.blockNumber];
        if (!verifier.verifyProof(proof, inputs)) revert InvalidProof(epoch);

        s.status = Status.Verified;
        emit AuditVerified(epoch, msg.sender);
    }

    function markUnhealthy(uint256 epoch) external {
        Snapshot storage s = snapshots[epoch];
        if (s.status != Status.Committed) revert NotCommitted(epoch);
        if (block.number <= s.deadline) revert DeadlineNotPassed(epoch);
        s.status = Status.Unhealthy;
        emit MarkedUnhealthy(epoch, msg.sender);
    }

    function statusOf(uint256 epoch) external view returns (Status) {
        return snapshots[epoch].status;
    }
}
