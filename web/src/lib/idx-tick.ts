/**
 * Official BEI (IDX) tick size (fraksi harga) per PRD v1.1 Section 5.5.
 */
export function getIdxTickSize(price: number): number {
  if (price < 200) return 1;
  if (price < 500) return 2;
  if (price < 2000) return 5;
  if (price < 5000) return 10;
  return 25;
}

export function roundIdxPrice(
  price: number,
  direction: "up" | "down"
): number {
  const tick = getIdxTickSize(price);
  return direction === "up"
    ? Math.ceil(price / tick) * tick
    : Math.floor(price / tick) * tick;
}
