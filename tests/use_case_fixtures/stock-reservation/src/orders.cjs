"use strict";

const { reserve } = require("./inventory.cjs");

function placeOrder(catalogue, sku, quantity) {
  const item = catalogue.get(sku);
  if (!item) return { reserved: false, reason: "unknown_sku" };
  return reserve(item, quantity);
}

module.exports = { placeOrder };
