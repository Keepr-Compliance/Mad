/**
 * @jest-environment node
 *
 * BACKLOG-4274 P5a: the committed menu-bar images decode as non-empty template images (the unit suites mock
 * nativeImage, so this is the only check on the bytes), the icon is created in one place, main.ts installs it
 * once after the Keepr Cloud engine, and no production file calls the login-item API.
 */
import * as fs from "fs";
import * as path from "path";
import * as zlib from "zlib";

const ELECTRON = path.resolve(__dirname, "../..");

/** CRC-32 as PNG defines it (zlib.crc32 is not in every Node the CI runs). */
function crc32(bytes: Buffer): number {
  let c = 0xffffffff;
  for (const b of bytes) {
    c ^= b;
    for (let k = 0; k < 8; k++) c = c & 1 ? (c >>> 1) ^ 0xedb88320 : c >>> 1;
  }
  return (c ^ 0xffffffff) >>> 0;
}

function decodePng(file: string): { width: number; height: number; opaque: number; transparent: number; colored: number } {
  const buf = fs.readFileSync(file);
  expect(buf.subarray(0, 8).equals(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]))).toBe(true);
  let off = 8;
  let width = 0;
  let height = 0;
  const idat: Buffer[] = [];
  let sawEnd = false;
  while (off < buf.length) {
    const len = buf.readUInt32BE(off);
    const type = buf.subarray(off + 4, off + 8).toString("latin1");
    const data = buf.subarray(off + 8, off + 8 + len);
    const crc = buf.readUInt32BE(off + 8 + len);
    expect(crc32(buf.subarray(off + 4, off + 8 + len))).toBe(crc);
    if (type === "IHDR") {
      width = data.readUInt32BE(0);
      height = data.readUInt32BE(4);
      // 8-bit RGBA, no interlace: the only layout decoded below.
      expect([data[8], data[9], data[12]]).toEqual([8, 6, 0]);
    } else if (type === "IDAT") idat.push(data);
    else if (type === "IEND") sawEnd = true;
    off += 12 + len;
  }
  expect(sawEnd).toBe(true);
  const raw = zlib.inflateSync(Buffer.concat(idat));
  const stride = width * 4;
  expect(raw.length).toBe(height * (stride + 1));
  let opaque = 0;
  let transparent = 0;
  let colored = 0;
  for (let y = 0; y < height; y++) {
    // Filter type 0 only (what the generator writes).
    expect(raw[y * (stride + 1)]).toBe(0);
    for (let x = 0; x < width; x++) {
      const p = y * (stride + 1) + 1 + x * 4;
      if (raw[p + 3] === 0) transparent++;
      else opaque++;
      if (raw[p] !== 0 || raw[p + 1] !== 0 || raw[p + 2] !== 0) colored++;
    }
  }
  return { width, height, opaque, transparent, colored };
}

describe("the template images", () => {
  it.each([
    ["trayTemplate.png", 16],
    ["trayTemplate@2x.png", 32],
  ])("%s: %ipx square, black only, both drawn and transparent pixels", (name, size) => {
    const png = decodePng(path.join(ELECTRON, "assets", name));
    expect([png.width, png.height]).toEqual([size, size]);
    expect(png.opaque).toBeGreaterThan(size);
    expect(png.transparent).toBeGreaterThan(size);
    expect(png.colored).toBe(0);
  });

  it("are inside the packaged files (package.json build.files includes electron/**)", () => {
    const pkg = JSON.parse(fs.readFileSync(path.resolve(ELECTRON, "../package.json"), "utf8"));
    expect(pkg.build.files).toContain("electron/**/*");
  });
});

function productionFiles(dir: string, out: string[] = []): string[] {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    if (e.name === "node_modules" || e.name === "__tests__" || e.name.startsWith(".")) continue;
    const p = path.join(dir, e.name);
    if (e.isDirectory()) productionFiles(p, out);
    else if (/\.(ts|tsx)$/.test(e.name) && !/\.(test|spec)\.(ts|tsx)$/.test(e.name) && !e.name.endsWith(".d.ts")) out.push(p);
  }
  return out;
}

describe("source", () => {
  const files = productionFiles(ELECTRON);
  const hits = (needle: string) => files.filter((f) => fs.readFileSync(f, "utf8").includes(needle)).map((f) => path.relative(ELECTRON, f));

  it("the scan reads the electron sources", () => {
    expect(files.length).toBeGreaterThan(300);
  });

  it("the icon is created in exactly one place", () => {
    expect(hits("new Tray(")).toEqual([path.join("bootstrap", "installMenuBar.ts")]);
  });

  it("the login-item API is called from exactly one file (BACKLOG-4274 P5a PR B: its port and refusal checks)", () => {
    expect(hits("setLoginItemSettings")).toEqual([path.join("services", "backgroundSync", "loginItem.ts")]);
    expect(hits("getLoginItemSettings")).toEqual([path.join("services", "backgroundSync", "loginItem.ts")]);
  });

  it("main.ts installs the login-item controller once, after the Keepr Cloud engine", () => {
    const main = fs.readFileSync(path.join(ELECTRON, "main.ts"), "utf8");
    expect(main.split("installLoginItem();").length - 1).toBe(1);
    expect(main.indexOf("installLoginItem();")).toBeGreaterThan(main.indexOf("    installCloudSync();"));
  });

  it("main.ts installs the menu bar once, after the Keepr Cloud engine", () => {
    const main = fs.readFileSync(path.join(ELECTRON, "main.ts"), "utf8");
    expect(main.split("installMenuBar({ createWindow });").length - 1).toBe(1);
    expect(main.indexOf("installMenuBar({ createWindow });")).toBeGreaterThan(main.indexOf("    installCloudSync();"));
  });
});
