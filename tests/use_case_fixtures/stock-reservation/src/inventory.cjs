"use strict";

function reserve(item, quantity) {
  if (!Number.isSafeInteger(quantity) || quantity <= 0) {
    return { reserved: false, reason: "invalid_quantity" };
  }
  if (item.available <= quantity) {
    return { reserved: false, reason: "insufficient_stock" };
  }
  item.available -= quantity;
  return { reserved: true, remaining: item.available };
}

module.exports = { reserve };
