import assert from 'node:assert/strict';
import {mkdtemp, mkdir, readFile, realpath, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {dirname, join} from 'node:path';
import {EventEmitter, once} from 'node:events';
import {createToolchainFingerprint} from '../src/simulab_desktop/compiler_runtime/toolchain-fingerprint.mjs';
import {createCompanion} from '../src/simulab_desktop/compiler_runtime/service.mjs';
import test from 'node:test';
import {createEspCoreCache, espCompileJobs, espCorePlan} from '../src/simulab_desktop/compiler_runtime/esp-core-cache.mjs';

const archive = Buffer.from('!<arch>\nexample SDK object payload');
const fingerprint = 'f'.repeat(64);
const name = 'esp32_esp32_esp32s3_123';
const path = (...parts) => join(...parts, 'cores', name, 'core.a');

test('persists only the validated archive and copies it into a new private host', async (t) => {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'simulab-core-test-')));
  t.after(() => rm(root, {recursive: true, force: true}));
  const cacheDir = join(root, 'shared'), compiled = join(root, 'original'), warm = join(root, 'next');
  const cache = createEspCoreCache(cacheDir);
  await mkdir(join(compiled, 'cores', name), {recursive: true});
  await writeFile(path(compiled), archive);
  await writeFile(join(compiled, 'sketch-source'), 'my sketch');
  assert.equal(await cache.restore('esp32s3', fingerprint, warm), false);
  await cache.save('esp32s3', fingerprint, compiled);
  await rm(compiled, {recursive: true});
  assert.equal(await cache.restore('esp32s3', 'e'.repeat(64), warm), false);
  assert.equal(await cache.restore('esp32', fingerprint, warm), false);
  assert.equal(await cache.restore('esp32s3', fingerprint, warm), true);
  assert.deepEqual(await readFile(path(warm)), archive);
  await assert.rejects(readFile(join(warm, 'sketch-source')), {code: 'ENOENT'});

  await writeFile(path(warm), Buffer.from('changed private copy'));
  assert.equal(await cache.restore('esp32s3', fingerprint, warm), true);
  assert.deepEqual(await readFile(path(warm)), archive);

  const persisted = join(cacheDir, 'esp32s3.core');
  const damaged = await readFile(persisted);
  damaged[damaged.length-1] ^= 1;
  await writeFile(persisted, damaged);
  assert.equal(await cache.restore('esp32s3', fingerprint, join(root, 'corrupt')), false);
});

test('uses cached cores only for ESP profiles without sketch or environment compiler overrides', () => {
  const normal = [{name: 'sketch.ino', content: '#include <WiFi.h>'}];
  const flags = {name: 'Build_Opt.h', content: '-DHELLO=1'};
  assert.equal(espCorePlan('esp32s3', normal, {}).shared, true);
  assert.equal(espCorePlan('yd-n16r8', normal, {}).shared, true);
  assert.equal(espCorePlan('esp32', normal, {}).shared, true);
  assert.equal(espCorePlan('uno', normal, {}).shared, false);
  assert.equal(espCorePlan('esp32s3', normal, {CPLUS_INCLUDE_PATH: 'custom'}).shared, false);
  const custom = espCorePlan('esp32s3', [...normal, flags], {});
  assert.equal(custom.shared, false);
  assert.equal(custom.customFlags, true);
  assert.notEqual(custom.stamp, espCorePlan('esp32s3', normal, {}).stamp);
});

test('bounds parallel workers under memory pressure and on high-core hosts', () => {
  const gib = 2 ** 30;
  assert.equal(espCompileJobs(14, gib), 3);
  assert.equal(espCompileJobs(14, 6 * gib), 14);
  assert.equal(espCompileJobs(64, 32 * gib), 16);
  assert.equal(espCompileJobs(2, 32 * gib), 2);
});

test('new compiler hosts reuse ESP cores but isolate edited sources and GCC response files', async (t) => {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'simulab-core-host-')));
  t.after(() => rm(root, {recursive: true, force: true}));
  const core = join(root, 'shared');
  const invocations = [];

  async function start(name, snapshots = []) {
    const host = join(root, name);
    const runner = async (args, options) => {
      const sketch = await readFile(join(args.at(-1), 'sketch.ino'), 'utf8');
      const reusableCore = options.arduinoCachePath;
      let existing = null;
      if (reusableCore) {
        existing = await readFile(path(reusableCore)).catch(() => null);
        await mkdir(dirname(path(reusableCore)), {recursive: true});
        await writeFile(path(reusableCore), archive);
      }
      await writeFile(join(args[args.indexOf('--output-dir') + 1], 'sketch.ino.merged.bin'), sketch);
      invocations.push({reused: existing !== null, shared: Boolean(reusableCore), sketch});
      return {code: 0, stdout: '', stderr: ''};
    };
    runner.fingerprint = async () => snapshots.shift() ?? fingerprint;
    runner.supportsEspCoreCache = async () => true;
    const token = '0123456789abcdef';
    const server = createCompanion({token, origins: [], root: host, runner, espCoreCacheDir: core});
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    t.after(() => { server.closeAllConnections(); server.close(); });
    return async (source, extra = [], expectSuccess = true) => {
      const response = await fetch('http://127.0.0.1:' + server.address().port + '/compile', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + token},
        body: JSON.stringify({board: 'esp32s3', files: [{name: 'sketch.ino', content: source}, ...extra]}),
      });
      assert.equal(response.status, 200);
      const build = await response.json();
      assert.equal(build.success, expectSuccess);
      return build;
    };
  }

  const cold = await start('host-a');
  assert.equal((await cold('first source')).coreCacheRestored, false);
  const reopened = await start('host-b');
  assert.equal((await reopened('changed source')).coreCacheRestored, true);
  assert.equal((await reopened('changed source')).cached, true);
  const custom = [{name: 'build_opt.h', content: '-DHELLO=1'}];
  assert.equal((await reopened('changed source', custom)).cached, false);
  assert.equal((await reopened('changed source', custom)).cached, false);
  const inputChanged = await start('host-changing', ['a'.repeat(64), 'b'.repeat(64), 'b'.repeat(64), 'b'.repeat(64)]);
  assert.equal((await inputChanged('started with old SDK', [], false)).coreCacheRestored, false);
  assert.equal((await inputChanged('retry with new SDK')).coreCacheRestored, false);
  assert.deepEqual(invocations, [
    {reused: false, shared: true, sketch: 'first source'},
    {reused: true, shared: true, sketch: 'changed source'},
    {reused: false, shared: false, sketch: 'changed source'},
    {reused: false, shared: false, sketch: 'changed source'},
    {reused: false, shared: true, sketch: 'started with old SDK'},
    {reused: false, shared: true, sketch: 'retry with new SDK'},
  ]);
});

test('noisy filesystem monitoring falls back to fresh complete fingerprints', async (t) => {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'simulab-noisy-fingerprint-')));
  t.after(() => rm(root, {recursive: true, force: true}));
  const sdk = join(root, 'platform');
  await mkdir(sdk);
  const header = join(sdk, 'board.h');
  await writeFile(header, '#define GPIO 4');
  const cli = async (args) => {
    const result = args[0] === 'config'
      ? {config: {directories: {data: root, user: root}}}
      : {builder_result: {build_properties: ['runtime.platform.path=' + sdk]}};
    return {code: 0, stdout: JSON.stringify(result)};
  };
  const getFingerprint = createToolchainFingerprint({cli, watch(_path, _options, changed) {
    const handle = Object.assign(new EventEmitter(), {unref() {}, close() {}});
    queueMicrotask(() => changed('change', undefined));
    return handle;
  }});
  t.after(() => getFingerprint.close());
  const first = await getFingerprint('esp32s3', sdk);
  await writeFile(header, '#define GPIO 5');
  assert.notEqual(await getFingerprint('esp32s3', sdk), first);
});
