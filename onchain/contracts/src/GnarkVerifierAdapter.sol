// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IVerifier} from "./IVerifier.sol";
import {Verifier} from "./Verifier.sol";

contract GnarkVerifierAdapter is IVerifier {
    Verifier public immutable gnark;

    constructor(Verifier gnark_) {
        gnark = gnark_;
    }

    function verifyProof(bytes calldata proof, uint256[3] calldata publicInputs) external view returns (bool) {
        if (proof.length != 256) return false;
        uint256[8] memory p = abi.decode(proof, (uint256[8]));
        try gnark.verifyProof(p, publicInputs) {
            return true;
        } catch {
            return false;
        }
    }
}
