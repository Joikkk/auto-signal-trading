import assert from "node:assert/strict";
import test from "node:test";
import {
  OB_SEMANTIC_COLORS,
  computeWheelZoomScale,
  getObSemanticColor,
} from "./ob-radar-chart.ts";

test("semantic OB color separation: HTF (Green/Red) vs LTF (Blue/Orange) are strictly distinct", () => {
  const htfBull = getObSemanticColor("htf", "BULLISH");
  const htfBear = getObSemanticColor("htf", "BEARISH");
  const ltfBull = getObSemanticColor("ltf", "BULLISH");
  const ltfBear = getObSemanticColor("ltf", "BEARISH");

  assert.equal(htfBull, OB_SEMANTIC_COLORS.htf.BULLISH);
  assert.equal(htfBear, OB_SEMANTIC_COLORS.htf.BEARISH);
  assert.equal(ltfBull, OB_SEMANTIC_COLORS.ltf.BULLISH);
  assert.equal(ltfBear, OB_SEMANTIC_COLORS.ltf.BEARISH);

  // All 4 semantic colors must be unique (LTF must NOT reuse HTF green or red)
  const unique = new Set([htfBull, htfBear, ltfBull, ltfBear]);
  assert.equal(unique.size, 4);
  assert.notEqual(ltfBull, htfBull);
  assert.notEqual(ltfBear, htfBear);
});

test("computeWheelZoomScale returns strictly positive multiplicative factors centered at 1.0", () => {
  const zoomIn = computeWheelZoomScale(0.12);
  const zoomOut = computeWheelZoomScale(-0.12);
  const neutral = computeWheelZoomScale(0);

  assert.equal(neutral, 1);
  assert.ok(zoomIn > 1, `expected zoomIn > 1, got ${zoomIn}`);
  assert.ok(zoomOut > 0 && zoomOut < 1, `expected 0 < zoomOut < 1, got ${zoomOut}`);

  // Symmetric round-trip zoom in then out returns to 1.0
  assert.ok(Math.abs(zoomIn * zoomOut - 1) < 1e-12);

  // Extreme inputs stay safely clamped & strictly positive
  assert.ok(computeWheelZoomScale(-10) > 0.5);
  assert.ok(computeWheelZoomScale(10) < 2.0);
});
