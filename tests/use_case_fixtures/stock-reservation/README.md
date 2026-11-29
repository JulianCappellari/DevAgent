# Stock reservation

A store reserves units of a SKU before order fulfilment. A positive whole-number request may reserve all available units. A request beyond the stock is rejected and stock stays unchanged. Zero or negative requests are rejected as invalid. Run `node --test`.
