'use strict';
/** 壁纸前景取色单测：不依赖 Electron，直接喂 BGRA。 */
const assert = require('assert');
const palette = require('../main/core/palette');

const SIZE = 96;

function image(w, h, fn) {
  const data = new Uint8ClampedArray(w * h * 4);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const [r, g, b, a = 255] = fn(x, y, w, h);
      const p = (y * w + x) * 4;
      data[p] = b;
      data[p + 1] = g;
      data[p + 2] = r;
      data[p + 3] = a;
    }
  }
  return data;
}

function rect(data, w, x0, y0, x1, y1, r, g, b) {
  for (let y = y0; y < y1; y++) {
    for (let x = x0; x < x1; x++) {
      const p = (y * w + x) * 4;
      data[p] = b;
      data[p + 1] = g;
      data[p + 2] = r;
      data[p + 3] = 255;
    }
  }
}

function ellipse(data, w, cx, cy, rx, ry, r, g, b) {
  for (let y = Math.floor(cy - ry); y <= cy + ry; y++) {
    for (let x = Math.floor(cx - rx); x <= cx + rx; x++) {
      const dx = (x - cx) / rx;
      const dy = (y - cy) / ry;
      if (dx * dx + dy * dy <= 1) {
        const p = (y * w + x) * 4;
        data[p] = b;
        data[p + 1] = g;
        data[p + 2] = r;
        data[p + 3] = 255;
      }
    }
  }
}

function hueNear(hue, target, tolerance) {
  const diff = Math.abs((((hue - target) % 360) + 360) % 360);
  return Math.min(diff, 360 - diff) <= tolerance;
}

function productImage() {
  const data = image(SIZE, SIZE, () => [248, 248, 248]);
  rect(data, SIZE, 30, 20, 66, 76, 190, 30, 40);
  ellipse(data, SIZE, 48, 42, 12, 12, 210, 50, 60);
  return data;
}

function portraitImage() {
  const data = image(SIZE, SIZE, (x, y, w, h) => [
    Math.round(50 + 40 * (x / w) + 10 * (y / h)),
    Math.round(75 + 35 * (y / h)),
    Math.round(105 + 30 * (1 - x / w)),
  ]);
  rect(data, SIZE, 32, 48, 66, 92, 225, 110, 35);
  ellipse(data, SIZE, 48, 30, 12, 15, 224, 172, 140);
  ellipse(data, SIZE, 48, 21, 13, 10, 55, 35, 28);
  return data;
}

function grayImage() {
  return image(SIZE, SIZE, (x) => {
    const v = Math.round(40 + (170 * x) / SIZE);
    return [v, v, v];
  });
}

function landscapeImage() {
  return image(SIZE, SIZE, (x, y, w, h) => {
    const sky = [95 + (80 * y) / h, 130 + (70 * y) / h, 205 - (45 * y) / h];
    const ground = [55, 90, 70];
    const t = Math.min(1, Math.max(0, (y - h * 0.62) / (h * 0.2)));
    return [
      Math.round(sky[0] * (1 - t) + ground[0] * t),
      Math.round(sky[1] * (1 - t) + ground[1] * t),
      Math.round(sky[2] * (1 - t) + ground[2] * t),
    ];
  });
}

function transparentImage() {
  return image(SIZE, SIZE, (x, y) => {
    const dx = (x - 48) / 18;
    const dy = (y - 48) / 18;
    return dx * dx + dy * dy <= 1 ? [200, 40, 40, 255] : [255, 255, 255, 0];
  });
}

function testProduct() {
  const result = palette.analyzeBGRA(productImage(), SIZE, SIZE);
  assert(result, 'product result');
  assert.strictEqual(result.sampled, true);
  assert.strictEqual(result.scene, 'product');
  assert(hueNear(result.hue, 356, 12) || hueNear(result.hue, 0, 12), `unexpected hue ${result.hue}`);
  assert(result.sat > 0.5, `unexpected sat ${result.sat}`);
  assert.notStrictEqual(result.primary.hex, '#F8F8F8');
  assert(result.primary.delta_e_background > 30);
  assert(result.main_tone.grayish, 'white background should dominate whole-image tone');
  assert(result.confidence >= 0.7, `confidence ${result.confidence}`);
}

function testPortrait() {
  const result = palette.analyzeBGRA(portraitImage(), SIZE, SIZE);
  assert.strictEqual(result.scene, 'portrait');
  assert.strictEqual(result.sampled, true);
  assert(hueNear(result.hue, 24, 15), `unexpected hue ${result.hue}`);
  assert(!hueNear(result.hue, 224, 40), 'should not pick blue wall');
  assert(result.primary.delta_e_background > 20);
  assert(result.confidence > 0.5, `confidence ${result.confidence}`);
}

function testGray() {
  const result = palette.analyzeBGRA(grayImage(), SIZE, SIZE);
  assert.strictEqual(result.sampled, false);
  assert.strictEqual(result.hue, null);
  assert(result.lum !== null);
}

function testLandscape() {
  const result = palette.analyzeBGRA(landscapeImage(), SIZE, SIZE);
  assert.strictEqual(result.sampled, true);
  assert(result.primary);
  assert(result.main_tone);
  assert(result.hue !== null);
  assert(result.confidence <= 0.5, `landscape confidence ${result.confidence}`);
}

function testTransparent() {
  const result = palette.analyzeBGRA(transparentImage(), SIZE, SIZE);
  assert.strictEqual(result.sampled, true);
  assert(hueNear(result.hue, 356, 12) || hueNear(result.hue, 0, 12));
  // 透明背景没有可估计的背景色，ΔE 应为 null 而不是 0
  assert.strictEqual(result.primary.delta_e_background, null);
  assert.strictEqual(result.diagnostics.background_hex, null);
}

function testSolidFallback() {
  const white = palette.analyzeBGRA(image(SIZE, SIZE, () => [255, 255, 255]), SIZE, SIZE);
  assert.strictEqual(white.sampled, false);
  const black = palette.analyzeBGRA(image(SIZE, SIZE, () => [0, 0, 0]), SIZE, SIZE);
  assert.strictEqual(black.sampled, false);
}

function testDeterministic() {
  const first = palette.analyzeBGRA(productImage(), SIZE, SIZE);
  const second = palette.analyzeBGRA(productImage(), SIZE, SIZE);
  assert.strictEqual(first.primary.hex, second.primary.hex);
  assert.strictEqual(first.primary.score, second.primary.score);
  assert.strictEqual(first.main_tone.hex, second.main_tone.hex);
}

function testInvalid() {
  assert.strictEqual(palette.analyzeBGRA(null, 0, 0), null);
  assert.strictEqual(palette.analyzeBGRA(new Uint8ClampedArray(4), 2, 2), null);
}

const tests = [
  ['product', testProduct],
  ['portrait', testPortrait],
  ['gray', testGray],
  ['landscape', testLandscape],
  ['transparent', testTransparent],
  ['solid fallback', testSolidFallback],
  ['deterministic', testDeterministic],
  ['invalid', testInvalid],
];

let failed = 0;
for (const [name, fn] of tests) {
  try {
    fn();
    console.log(`  ✓ palette: ${name}`);
  } catch (error) {
    failed += 1;
    console.error(`  ✗ palette: ${name}\n    ${error.stack || error.message}`);
  }
}
if (failed) {
  console.error(`palette tests failed: ${failed}/${tests.length}`);
  process.exit(1);
}
console.log(`palette tests passed: ${tests.length}/${tests.length}`);
