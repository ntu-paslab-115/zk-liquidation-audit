// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console} from "forge-std/Script.sol";
import {PerpMarket} from "../src/PerpMarket.sol";

contract ExportSnapshot is Script {
    function run() external {
        string memory out = vm.envOr("OUT", string("data/accounts.json"));
        PerpMarket market = PerpMarket(vm.parseJsonAddress(vm.readFile("deployments/local.json"), ".market"));
        uint256 n = market.positionsLength();
        uint256 price = market.oracle().price();
        uint256 snapBlock = block.number;

        string memory all = "";
        string memory chunk = "";
        uint256 count;
        uint256 inChunk;
        for (uint256 id = 0; id < n; id++) {
            PerpMarket.Position memory p = market.getPosition(id);
            if (!p.open) continue;
            string memory item = string.concat(
                count == 0 ? "\n    " : ",\n    ",
                '{ "id": ',
                vm.toString(count),
                ', "position_id": ',
                vm.toString(id),
                ', "collateral": "',
                vm.toString(uint256(p.collateral)),
                '", "size": "',
                p.isLong ? "" : "-",
                vm.toString(uint256(p.size)),
                '", "entry_price": "',
                vm.toString(uint256(p.entryPrice)),
                '" }'
            );
            chunk = string.concat(chunk, item);
            count++;
            if (++inChunk == 64) {
                all = string.concat(all, chunk);
                chunk = "";
                inChunk = 0;
            }
        }
        all = string.concat(all, chunk);

        uint256 nPow2 = 1;
        while (nPow2 < count) nPow2 <<= 1;
        require(nPow2 <= 65536, "too many accounts for circuit");

        string memory json = string.concat(
            "{\n",
            '  "version": 1,\n',
            '  "block_number": ',
            vm.toString(snapBlock),
            ",\n",
            '  "price": "',
            vm.toString(price),
            '",\n',
            '  "maintenance_margin_bps": ',
            vm.toString(market.mmrBps()),
            ",\n",
            '  "decimals": { "collateral": 6, "size": 6, "price": 6 },\n',
            '  "n": ',
            vm.toString(nPow2),
            ",\n",
            '  "accounts": [',
            all,
            "\n  ]\n}\n"
        );
        vm.writeFile(out, json);

        console.log("exported accounts:", count);
        console.log("n (power of two) :", nPow2);
        console.log("price            :", price);
        console.log("block_number     :", snapBlock);
        console.log("file             :", out);
    }
}
