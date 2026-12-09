'use strict';
/** 预设壁纸取色：mock electron，验证 wall.theme() 能读取 assets/default-wallpaper*.png。 */
const assert = require('assert');
const Module = require('module');
const path = require('path');

const ROOT = path.join(__dirname, '..');

function productBitmap(size = 96) {
  const data = Buffer.alloc(size * size * 4);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const p = (y * size + x) * 4;
      const inside = x >= 30 && x < 66 && y >= 20 && y < 76;
      const r = inside ? 190 : 248;
      const g = inside ? 30 : 248;
      const b = inside ? 40 : 248;
      data[p] = b;
      data[p + 1] = g;
      data[p + 2] = r;
      data[p + 3] = 255;
    }
  }
  return data;
}

const bitmap = productBitmap();
const fakeImage = {
  isEmpty: () => false,
  getSize: () => ({ width: 96, height: 96 }),
  resize: () => fakeImage,
  getBitmap: () => bitmap,
};

const electronMock = {
  app: {
    getAppPath: () => ROOT,
    getPath: () => path.join(ROOT, '.tmp', 'preset-userdata'),
  },
  dialog: {
    showOpenDialog: async () => ({ canceled: true, filePaths: [] }),
  },
  protocol: {},
  net: {},
  nativeImage: {
    createFromPath: () => fakeImage,
    createFromBuffer: () => fakeImage,
  },
};

const originalLoad = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === 'electron') return electronMock;
  return originalLoad.call(this, request, parent, isMain);
};

let wall;
try {
  wall = require('../main/core/wallpaper');
} finally {
  Module._load = originalLoad;
}

function testPresetSource() {
  for (const source of [
    'assets/default-wallpaper.png',
    'assets/default-wallpaper-day.png',
    'assets/default-wallpaper-light.png',
  ]) {
    const theme = wall.theme(source);
    assert(theme, `${source} theme`);
    assert.strictEqual(theme.sampled, true, `${source} should sample`);
    assert.strictEqual(theme.source, source);
    assert.strictEqual(theme.primary.role, 'primary');
    assert(theme.hue > 340 || theme.hue < 20, `${source} hue ${theme.hue}`);
  }
}

function testRejectsEscapes() {
  for (const source of ['assets/evil.png', 'assets/../main.js', '../main.js', 'wall-not-managed.png']) {
    const theme = wall.theme(source);
    assert.strictEqual(theme.sampled, false, `${source} should not sample`);
  }
}

try {
  testPresetSource();
  console.log('  ✓ preset theme: all built-in wallpapers sampled');
  testRejectsEscapes();
  console.log('  ✓ preset theme: path escapes rejected');
  console.log('preset theme tests passed: 2/2');
} catch (error) {
  console.error(error.stack || error.message);
  process.exit(1);
}
