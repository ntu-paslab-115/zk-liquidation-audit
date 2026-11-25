// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

contract MockOracle {
    uint256 public price;
    address public immutable owner;

    event PriceUpdated(uint256 oldPrice, uint256 newPrice, uint256 blockNumber);

    error NotOwner();
    error ZeroPrice();

    constructor(uint256 initialPrice) {
        if (initialPrice == 0) revert ZeroPrice();
        owner = msg.sender;
        price = initialPrice;
        emit PriceUpdated(0, initialPrice, block.number);
    }

    function setPrice(uint256 newPrice) external {
        if (msg.sender != owner) revert NotOwner();
        if (newPrice == 0) revert ZeroPrice();
        emit PriceUpdated(price, newPrice, block.number);
        price = newPrice;
    }
}
