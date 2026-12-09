// Draws public/share-card.png, the share image for pages without their own: bun run share-card
// Everything is pixel art on one grid, so the output does not depend on installed fonts.
import { readFile } from "node:fs/promises";
import sharp from "sharp";

const WIDTH = 1200;
const HEIGHT = 630;
const CELL = 10;

const COLORS = {
  background: "#131718",
  text: "#f4efe6",
  textShadow: "#3b1411",
  dust: "#c8322a",
  dustLit: "#ff5a3c",
  lampFrame: "#7a4a1c",
  lampGlass: "#ffcf4a",
  lampCore: "#fff3c2",
};

// 7 rows per glyph; `#` is a filled cell.
const GLYPHS: Record<string, string[]> = {
  R: ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
  E: ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
  D: ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
  S: [".###.", "#...#", "#....", ".###.", "....#", "#...#", ".###."],
  T: ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
  O: [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
  N: ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
  Q: [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
  U: ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
  I: ["###", ".#.", ".#.", ".#.", ".#.", ".#.", "###"],
};

// A lit lamp, 9×9: frame, glass and a bright core.
const LAMP = [
  "fffffffff",
  "fgggcgggf",
  "fgcgggcgf",
  "fggcccggf",
  "fcgcccgcf",
  "fggcccggf",
  "fgcgggcgf",
  "fgggcgggf",
  "fffffffff",
];

type Cell = [x: number, y: number];

function rect([x, y]: Cell, fill: string, size: number) {
  return `<rect x="${x * size}" y="${y * size}" width="${size}" height="${size}" fill="${fill}"/>`;
}

function wordCells(word: string, left: number, top: number): Cell[] {
  const cells: Cell[] = [];
  let x = left;
  for (const letter of word) {
    const glyph = GLYPHS[letter];
    if (!glyph) throw new Error(`No glyph for ${letter}`);
    glyph.forEach((row, dy) => {
      Array.from(row).forEach((pixel, dx) => {
        if (pixel === "#") cells.push([x + dx, top + dy]);
      });
    });
    x += Math.max(...glyph.map((row) => row.length)) + 1;
  }
  return cells;
}

// The squid comes from the favicon: a 16-cell grid drawn in a 64-unit box.
const favicon = await readFile(new URL("../src/ui/favicon.svg", import.meta.url), "utf8");
const squidPaths = favicon.match(/<path [^>]+\/>/g)?.join("") ?? "";
if (squidPaths === "") throw new Error("No squid paths in favicon.svg");

// The squid, wire and lamp share a 10 px grid; the squid's cells are 2×2 of it.
const squidLeft = 13;
const squidTop = 12;

// The wordmark has its own 12 px grid so its strokes are not as heavy as the squid's.
const TEXT_CELL = 12;
const textLeft = 44;
const textCells = [...wordCells("REDSTONE", textLeft, 15), ...wordCells("SQUID", textLeft, 25)];

// A wire drops from the squid's middle tentacle, runs under the wordmark and lights a lamp.
const wireColumn = squidLeft + 15;
const wireRow = 48;
const lampLeft = 100;
const lampTop = wireRow - 3;
const wire: Cell[] = [];
for (let y = squidTop + 30; y < wireRow; y++) wire.push([wireColumn, y], [wireColumn + 1, y]);
for (let x = wireColumn; x < lampLeft; x++) wire.push([x, wireRow], [x, wireRow + 1]);
const lampFills: Record<string, string> = {
  f: COLORS.lampFrame,
  g: COLORS.lampGlass,
  c: COLORS.lampCore,
};
const lampCells = LAMP.flatMap((row, dy) =>
  Array.from(row, (key, dx) => {
    const fill = lampFills[key];
    if (fill === undefined) throw new Error(`No lamp colour for ${key}`);
    return { cell: [lampLeft + dx, lampTop + dy] as Cell, fill };
  }),
);
const squidCenter = { x: (squidLeft + 16) * CELL, y: (squidTop + 16) * CELL };
const lampCenter = { x: (lampLeft + 4.5) * CELL, y: (lampTop + 4.5) * CELL };

const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${WIDTH}" height="${HEIGHT}" viewBox="0 0 ${WIDTH} ${HEIGHT}">
  <defs>
    <pattern id="dots" width="${CELL * 3}" height="${CELL * 3}" patternUnits="userSpaceOnUse">
      <rect width="2" height="2" fill="#ffffff" fill-opacity="0.05"/>
    </pattern>
    <radialGradient id="squid-glow">
      <stop offset="0" stop-color="${COLORS.dust}" stop-opacity="0.32"/>
      <stop offset="1" stop-color="${COLORS.dust}" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="lamp-glow">
      <stop offset="0" stop-color="${COLORS.lampGlass}" stop-opacity="0.4"/>
      <stop offset="1" stop-color="${COLORS.lampGlass}" stop-opacity="0"/>
    </radialGradient>
    <filter id="wire-glow" x="-10%" y="-50%" width="120%" height="200%">
      <feGaussianBlur stdDeviation="6"/>
    </filter>
  </defs>
  <rect width="${WIDTH}" height="${HEIGHT}" fill="${COLORS.background}"/>
  <rect width="${WIDTH}" height="${HEIGHT}" fill="url(#dots)"/>
  <circle cx="${squidCenter.x}" cy="${squidCenter.y}" r="280" fill="url(#squid-glow)"/>
  <circle cx="${lampCenter.x}" cy="${lampCenter.y}" r="150" fill="url(#lamp-glow)"/>
  <g shape-rendering="crispEdges">
    <g filter="url(#wire-glow)" opacity="0.8">${wire.map((cell) => rect(cell, COLORS.dustLit, CELL)).join("")}</g>
    ${wire.map((cell, i) => rect(cell, i % 3 === 0 ? COLORS.dustLit : COLORS.dust, CELL)).join("")}
    ${lampCells.map(({ cell, fill }) => rect(cell, fill, CELL)).join("")}
    <g transform="translate(${squidLeft * CELL} ${squidTop * CELL}) scale(${(2 * CELL) / 4})">${squidPaths}</g>
    <g transform="translate(4 4)">${textCells.map((cell) => rect(cell, COLORS.textShadow, TEXT_CELL)).join("")}</g>
    ${textCells.map((cell) => rect(cell, COLORS.text, TEXT_CELL)).join("")}
  </g>
</svg>`;

await sharp(Buffer.from(svg))
  .png({ compressionLevel: 9 })
  .toFile(new URL("../public/share-card.png", import.meta.url).pathname);
