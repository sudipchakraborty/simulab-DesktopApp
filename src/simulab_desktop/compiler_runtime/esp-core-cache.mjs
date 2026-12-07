import { createHash, randomBytes } from 'node:crypto';
import { lstat, mkdir, open, readdir, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { availableParallelism, freemem } from 'node:os';

const boards = new Set(['esp32', 'esp32s3', 'yd-n16r8']);
const hex = /^[a-f0-9]{64}$/;
const coreDirectory = /^[A-Za-z0-9_][A-Za-z0-9_.,-]{0,99}$/;
const maxCoreBytes = 64 * 1024 * 1024;
const maxHeaderBytes = 1024;
const archiveMagic = Buffer.from('!<arch>\n');
const digest = (bytes) => createHash('sha256').update(bytes).digest('hex');
const compare = (path) => process.platform === 'win32' ? resolve(path).toLowerCase() : resolve(path);

/** @brief Choose an isolated or reusable ESP core build for the current inputs.
 * @details ESP32 platform hooks apply sketch build_opt.h flags to the SDK core.
 * External path overrides and custom flags must not use a standard cached core.
 */
export function espCorePlan(board, files, environment = process.env) {
  if (!boards.has(board)) return { shared: false, customFlags: false, stamp: 'default' };
  const flags = files.find(({ name }) => name.toLowerCase() === 'build_opt.h');
  const external = ['CPATH', 'C_INCLUDE_PATH', 'CPLUS_INCLUDE_PATH', 'OBJC_INCLUDE_PATH',
    'LIBRARY_PATH', 'GCC_EXEC_PREFIX', 'COMPILER_PATH'].some((key) => environment[key]);
  const shared = !flags && !external;
  return { shared, customFlags: Boolean(flags), stamp: shared ? 'standard' : 'isolated' };
}

/** @brief Size ESP compiler fan-out using CPU capacity and available memory. */
export function espCompileJobs(cpu = availableParallelism(), available = freemem()) {
  const mib = 1024 * 1024;
  const memorySlots = Math.max(1, Math.floor((available - 384 * mib) / (192 * mib)));
  return Math.max(1, Math.min(cpu, 16, memorySlots));
}

async function plainDirectory(path) {
  const info = await lstat(path);
  if (!info.isDirectory() || compare(await realpath(path)) !== compare(path)) throw new Error('Unexpected cache directory');
}

async function readBounded(path, max) {
  const metadata = await lstat(path);
  if (!metadata.isFile() || metadata.size > max ||
      compare(await realpath(path)) !== compare(path)) throw new Error('Unexpected core cache file');
  const file = await open(path, 'r');
  try {
    const info = await file.stat();
    if (!info.isFile() || info.size > max) throw new Error('Unexpected core cache size');
    const buffer = Buffer.alloc(info.size);
    let offset = 0;
    while (offset < info.size) {
      const { bytesRead } = await file.read(buffer, offset, info.size - offset, offset);
      if (bytesRead === 0) throw new Error('Incomplete core archive');
      offset += bytesRead;
    }
    return buffer;
  } finally {
    await file.close();
  }
}

async function writeAtomically(path, bytes) {
  const temporary = path + '-' + randomBytes(8).toString('hex') + '.tmp';
  try {
    await writeFile(temporary, bytes, { flag: 'wx', mode: 0o600 });
    await rename(temporary, path);
  } finally {
    await rm(temporary, { force: true }).catch(() => {});
  }
}

function isArchive(bytes) {
  return bytes.length > archiveMagic.length && bytes.subarray(0, archiveMagic.length).equals(archiveMagic);
}

/** @brief Keep one verified Arduino SDK archive per ESP profile and copy it into private builds.
 * @param root Application-owned cache parent for released archives.
 * @details Entries contain a toolchain fingerprint and SHA-256, and only successful builds publish.
 * The compiler works exclusively in the caller's private cache. Renaming complete entries into
 * place tolerates concurrent hosts and never shares sketch files, output or partial SDK archives.
 */
export function createEspCoreCache(root) {
  return {
    async restore(board, fingerprint, buildPath) {
      if (!boards.has(board) || !hex.test(fingerprint)) return false;
      try {
        await plainDirectory(root);
        const packed = await readBounded(join(root, board + '.core'), maxCoreBytes + maxHeaderBytes);
        const end = packed.indexOf(10);
        if (end < 0 || end >= maxHeaderBytes) return false;
        const [savedFingerprint, name, checksum] = JSON.parse(packed.subarray(0, end).toString());
        const bytes = packed.subarray(end + 1);
        if (savedFingerprint !== fingerprint || typeof name !== 'string' || !coreDirectory.test(name)
            || bytes.length > maxCoreBytes || !isArchive(bytes) || checksum !== digest(bytes)) return false;
        const target = join(buildPath, 'cores', name);
        await mkdir(target, { recursive: true });
        await plainDirectory(target);
        // The compiler has not started, and only the requesting host can access this working directory.
        await writeAtomically(join(target, 'core.a'), bytes);
        return true;
      } catch {
        return false;
      }
    },
    async save(board, fingerprint, buildPath) {
      if (!boards.has(board) || !hex.test(fingerprint)) return;
      try {
        const cores = join(buildPath, 'cores');
        await plainDirectory(cores);
        const found = await readdir(cores, { withFileTypes: true });
        const archives = found.filter((entry) => entry.isDirectory() && coreDirectory.test(entry.name));
        if (archives.length !== 1) return;
        const name = archives[0].name;
        const archive = await readBounded(join(cores, name, 'core.a'), maxCoreBytes);
        if (!isArchive(archive)) return;
        try { await mkdir(root, { mode: 0o700 }); }
        catch (error) { if (error.code !== 'EEXIST') throw error; }
        await plainDirectory(root);
        const header = Buffer.from(JSON.stringify([fingerprint, name, digest(archive)]) + '\n');
        await writeAtomically(join(root, board + '.core'), Buffer.concat([header, archive]));
      } catch {
        // Cache storage is optional. A successful genuine build remains usable.
      }
    },
  };
}
