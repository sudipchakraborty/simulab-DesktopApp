/** @file Bounded SDHC single-block SPI storage. */
import { logic, powered, state } from "./part-electrical.mjs";

const BLOCK_SIZE = 512;
const BLOCK_COUNT = 8192;
const FAT_SECTORS = 32;
const IDLE = 1;
const ILLEGAL = 4;

function formatBlock(index) {
  const bytes = new Uint8Array(BLOCK_SIZE);
  const view = new DataView(bytes.buffer);
  const text = (offset, value) => bytes.set(new TextEncoder().encode(value), offset);
  const signature = () => view.setUint16(510, 0xaa55, true);
  if (index === 0) {
    bytes[450] = 0x04; // FAT16 partition using LBA start and size.
    view.setUint32(454, 1, true);
    view.setUint32(458, BLOCK_COUNT - 1, true);
    signature();
  } else if (index === 1) {
    bytes.set([0xeb, 0x3c, 0x90]);
    text(3, "SIMULAB ");
    view.setUint16(11, BLOCK_SIZE, true);
    bytes[13] = 1; // Sectors per cluster.
    view.setUint16(14, 1, true);
    bytes[16] = 2;
    view.setUint16(17, 512, true);
    view.setUint16(19, BLOCK_COUNT - 1, true);
    bytes[21] = 0xf8;
    view.setUint16(22, FAT_SECTORS, true);
    view.setUint16(24, 32, true);
    view.setUint16(26, 64, true);
    view.setUint32(28, 1, true);
    bytes[36] = 0x80;
    bytes[38] = 0x29;
    view.setUint32(39, 0x53494d55, true);
    text(43, "SIMULAB SD ");
    text(54, "FAT16   ");
    signature();
  } else if (index === 2 || index === 2 + FAT_SECTORS) {
    bytes.set([0xf8, 0xff, 0xff, 0xff]);
  }
  return bytes;
}

function crc16(bytes) {
  let crc = 0;
  for (const byte of bytes) {
    crc ^= byte << 8;
    for (let bit = 0; bit < 8; bit++) crc = ((crc << 1) ^ (crc & 0x8000 ? 0x1021 : 0)) & 65535;
  }
  return crc;
}

const CSD = Uint8Array.of(0x40, 0x0e, 0, 0x32, 0x5b, 0x59, 0, 0, 0, BLOCK_COUNT / 1024 - 1, 0x7f, 0x80, 0x0a, 0x40, 0, 1);
const CID = Uint8Array.of(0x53, 0x53, 0x4c, 0x53, 0x49, 0x4d, 0x55, 0x4c, 0x10, 0x51, 0x21, 0x45, 0x61, 1, 0xa1, 1);

/** @brief Mode-0 SDHC command/data and SPI transfer state driven by resolved pin edges. */
export class SpiCard {
  constructor(blocks = new Map()) {
    this.blocks = blocks;
    this.reset();
  }

  reset() {
    this.idle = true;
    this.app = false;
    this.byteDriven = false;
    this.selected = false;
    this.clock = null;
    this.written = this.read = 0;
    this.endTransfer();
  }

  endTransfer() {
    this.request = [];
    this.queue = [];
    this.bits = this.incoming = 0;
    this.outgoing = 255;
    this.pendingWrite = null;
    this.block = null;
  }

  push(...bytes) { this.queue.push(...bytes); }

  pushData(bytes) {
    const crc = crc16(bytes);
    this.push(0, 255, 0xfe, ...bytes, crc >> 8, crc & 255);
  }

  consume(byte) {
    if (this.pendingWrite !== null) {
      if (this.block === null) {
        if (byte === 0xfe) this.block = [];
        return;
      }
      this.block.push(byte);
      if (this.block.length === BLOCK_SIZE + 2) {
        this.blocks.set(this.pendingWrite, Uint8Array.from(this.block.slice(0, BLOCK_SIZE)));
        this.written++;
        this.block = this.pendingWrite = null;
        this.push(5, 0, 0, 255);
      }
      return;
    }
    if (!this.request.length && (byte & 0xc0) !== 0x40) return;
    this.request.push(byte);
    if (this.request.length < 6) return;
    const [command, a, b, c, d, crc] = this.request;
    this.request = [];
    const cmd = command & 63;
    const arg = a * 16777216 + b * 65536 + c * 256 + d;
    const status = this.idle ? IDLE : 0;
    const app = this.app;
    this.app = cmd === 55;
    if (cmd === 0 && crc === 0x95) {
      this.idle = true;
      this.push(IDLE);
    } else if (cmd === 8 && crc === 0x87) {
      this.push(status, 0, 0, c, d);
    } else if (cmd === 55) {
      this.push(status);
    } else if (cmd === 41 && app) {
      this.idle = false;
      this.push(0);
    } else if (cmd === 58) {
      this.push(status, this.idle ? 0 : 0xc0, 0xff, 0x80, 0);
    } else if (!this.idle && (cmd === 9 || cmd === 10)) {
      this.pushData(cmd === 9 ? CSD : CID);
    } else if (cmd === 13) {
      this.push(status, 0);
    } else if (!this.idle && cmd === 16) {
      this.push(arg === BLOCK_SIZE ? 0 : 0x40);
    } else if (!this.idle && (cmd === 17 || cmd === 24)) {
      if (arg >= BLOCK_COUNT) this.push(0x20);
      else if (cmd === 17) {
        this.read++;
        this.pushData(this.blocks.get(arg) ?? formatBlock(arg));
      } else {
        this.pendingWrite = arg;
        this.push(0);
      }
    } else {
      this.push(status | ILLEGAL);
    }
  }

  /** @brief Exchange a full byte over the emulator's hardware SPI master. */
  exchange(value) {
    if (!this.selected) return 255;
    this.byteDriven = true;
    const outgoing = this.queue.shift() ?? 255;
    this.consume(value);
    return outgoing;
  }

  update(_timeUs, pins) {
    if (!powered(pins, "VCC", "GND", 2.7, 5.5)) {
      if (this.selected || !this.idle) this.reset();
      return state({ powered: false });
    }
    const clock = logic(pins.SCK);
    const selected = logic(pins.CS) === 0;
    if (!selected && this.selected) {
      this.endTransfer();
      this.byteDriven = false;
    }
    if (selected && this.selected && !this.byteDriven) {
      if (this.clock === 0 && clock === 1) {
        this.incoming = ((this.incoming << 1) | (logic(pins.MOSI) ?? 1)) & 255;
        if (++this.bits === 8) this.consume(this.incoming);
      } else if (this.clock === 1 && clock === 0 && this.bits === 8) {
        this.outgoing = this.queue.shift() ?? 255;
        this.bits = this.incoming = 0;
      }
    }
    this.clock = clock;
    this.selected = selected;
    const miso = (this.outgoing >> (7 - (this.bits & 7))) & 1;
    return state({ powered: true, selected, initialized: !this.idle, blocksRead: this.read, blocksWritten: this.written, capacityBytes: BLOCK_SIZE * BLOCK_COUNT },
      selected && !this.byteDriven ? { MISO: miso * Math.min(pins.VCC, 3.3) } : {});
  }
}
