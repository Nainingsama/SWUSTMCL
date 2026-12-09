'use strict';
/**
 * 启动器更新核心逻辑回归测试（不联网）。
 * 通过 mock electron 让 updater 可以在纯 Node 下加载。
 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const Module = require('module');
const { test, assert, summary } = require('./lib');

const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'stmcl-updater-test-'));
const userData = path.join(tmpRoot, 'userdata');
fs.mkdirSync(userData, { recursive: true });

const electronMock = {
  app: {
    isPackaged: false,
    getVersion: () => '1.2.0',
    getPath: (name) => {
      if (name === 'userData') return userData;
      if (name === 'exe') return path.join(tmpRoot, 'STMCL.exe');
      return tmpRoot;
    },
  },
  safeStorage: {
    isEncryptionAvailable: () => false,
    encryptString: (s) => Buffer.from(String(s), 'utf8'),
    decryptString: (b) => Buffer.from(b).toString('utf8'),
  },
};

const originalLoad = Module._load;
Module._load = function load(request, parent, isMain) {
  if (request === 'electron') return electronMock;
  return originalLoad.call(this, request, parent, isMain);
};

const updater = require('../main/core/updater');
const AdmZip = require('adm-zip');

(async () => {
  await test('版本比较', () => {
    assert.equal(updater.compareVersion('1.2.3', '1.2.2'), 1);
    assert.equal(updater.compareVersion('1.2.3', '1.2.3'), 0);
    assert.equal(updater.compareVersion('1.2.3', '1.3.0'), -1);
  });

  await test('更新地址只允许皮肤站 HTTPS 域名', () => {
    assert.equal(updater.isAllowedUpdateUrl('https://www.swustmc.com/launcher-updates/1.2.3/app.zip'), true);
    assert.equal(updater.isAllowedUpdateUrl('https://github.com/a/b.zip'), false);
    assert.equal(updater.isAllowedUpdateUrl('http://www.swustmc.com/a.zip'), false);
    assert.equal(updater.isAllowedUpdateUrl('https://evil.example/swustmc.com/a.zip'), false);
  });

  await test('zip 结构校验', () => {
    const good = path.join(tmpRoot, 'good.zip');
    const zip = new AdmZip();
    zip.addFile('STMCL.exe', Buffer.from('x'));
    zip.addFile('resources/app.asar', Buffer.from('x'));
    zip.writeZip(good);
    const info = updater.explain(good);
    assert.equal(info.hasExe, true);
    assert.equal(info.hasResources, true);

    const bad = path.join(tmpRoot, 'bad.zip');
    const badZip = new AdmZip();
    badZip.addFile('readme.txt', Buffer.from('x'));
    badZip.writeZip(bad);
    assert.throws(() => updater.explain(bad), /结构不完整/);
  });

  await test('已下载缓存：版本更新才恢复，且必须有完整解压标记', () => {
    const updates = path.join(userData, 'updates');
    const staged = path.join(updates, 'staged-9.9.9');
    fs.mkdirSync(staged, { recursive: true });
    const sha = 'a'.repeat(64);
    fs.writeFileSync(path.join(staged, '.ready'), sha, 'utf8');
    fs.writeFileSync(path.join(updates, 'prepared.json'), JSON.stringify({
      version: '9.9.9',
      name: 'app-9.9.9.zip',
      size: 1,
      sha256: sha,
      notes: 'test',
      stagedDir: staged,
    }), 'utf8');

    const cached = updater.cachedPrepared();
    assert(cached && cached.version === '9.9.9', '应恢复到 9.9.9');

    fs.unlinkSync(path.join(staged, '.ready'));
    assert.equal(updater.cachedPrepared(), null, '缺少 .ready 不应恢复');
  });

  summary();
  fs.rmSync(tmpRoot, { recursive: true, force: true });
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
