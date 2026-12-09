'use strict';
/**
 * 加载器辅助逻辑回归测试：Forge 客户端库缺失检测（不联网、不运行安装器）。
 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const Module = require('module');
const { test, assert, summary } = require('./lib');

const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'stmcl-loaders-test-'));
const electronMock = {
  app: {
    isPackaged: false,
    getVersion: () => '1.0.0',
    getPath: () => tmpRoot,
  },
  safeStorage: { isEncryptionAvailable: () => false },
};
const originalLoad = Module._load;
Module._load = function load(request, parent, isMain) {
  if (request === 'electron') return electronMock;
  return originalLoad.call(this, request, parent, isMain);
};

const loaders = require('../main/core/loaders');
const meta = {
  clientVersion: '1.20.1',
  arguments: {
    game: ['--fml.forgeVersion', '47.4.20', '--fml.mcVersion', '1.20.1', '--fml.mcpVersion', '20230612.114412'],
  },
};

(async () => {
  await test('缺少 Forge client srg/extra/forge-client 时能检出', () => {
    const miss = loaders.missingForgeClient(tmpRoot, meta);
    assert(miss, '应返回缺失信息');
    assert.equal(miss.loaderVersion, '47.4.20');
    assert.equal(miss.missing.length, 3);
  });

  await test('三个库存在时不再触发安装器', () => {
    const clientDir = path.join(tmpRoot, 'libraries', 'net', 'minecraft', 'client', '1.20.1-20230612.114412');
    const forgeDir = path.join(tmpRoot, 'libraries', 'net', 'minecraftforge', 'forge', '1.20.1-47.4.20');
    fs.mkdirSync(clientDir, { recursive: true });
    fs.mkdirSync(forgeDir, { recursive: true });
    const zip = Buffer.concat([Buffer.from([0x50, 0x4b, 0x03, 0x04]), Buffer.alloc(2048)]);
    fs.writeFileSync(path.join(clientDir, 'client-1.20.1-20230612.114412-srg.jar'), zip);
    fs.writeFileSync(path.join(clientDir, 'client-1.20.1-20230612.114412-extra.jar'), zip);
    fs.writeFileSync(path.join(forgeDir, 'forge-1.20.1-47.4.20-client.jar'), zip);
    assert.equal(loaders.missingForgeClient(tmpRoot, meta), null);
  });

  await test('版本 JSON 已包含三个库时交给常规安装流程', () => {
    const complete = {
      ...meta,
      libraries: [
        { name: 'net.minecraft:client:1.20.1-x:srg' },
        { name: 'net.minecraft:client:1.20.1-x:extra' },
        { name: 'net.minecraftforge:forge:1.20.1-x:client' },
      ],
    };
    assert.equal(loaders.missingForgeClient(tmpRoot, complete), null);
  });

  summary();
  fs.rmSync(tmpRoot, { recursive: true, force: true });
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
