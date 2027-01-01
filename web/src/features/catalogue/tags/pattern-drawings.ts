/**
 * Small drawings of the official door patterns, from the front unless noted. Each is a square of
 * rows from top to bottom, and each character a pixel in `PALETTE`. Most follow the shapes the
 * detector looks for in `squid/core/builds/domain/pattern_catalogue.py`.
 */
const PALETTE: Record<string, string> = {
  // Door blocks, from the front layer (0) to the deepest (4), and the air between them.
  I: "#7f8b90",
  ".": "#18201c",
  "0": "#eef1ea",
  "1": "#c3cbc4",
  "2": "#949f97",
  "3": "#68746c",
  "4": "#3c4741",
  g: "#a9dcec",
  G: "#5f9db2",
  w: "#effbff",
  d: "#37697a",
  L: "#ffe08a",
  l: "#f5a833",
  b: "#7d4a1e",
  t: "#db4b3a",
  T: "#f4e9e4",
  k: "#2a2a2a",
  s: "#ead9a6",
  S: "#cfb87a",
  r: "#d22f20",
  R: "#8e1710",
  h: "#5d6a62",
  i: "#d5dadc",
  n: "#8a6238",
  c: "#e0574a",
};

const LAMP =
  "000000000 000000000 00bbbbb00 00bLlLb00 00blLlb00 00bLlLb00 00bbbbb00 000000000 000000000";
const SAND = "sSsss sssSs Sssss ssSsS sssss";
const FUNNEL = "00000 02220 02420 02220 00000";

/** By slug. Rails are seen from above, and a Stargate is open, since a closed one is a glass door. */
const DRAWINGS: Record<string, string> = {
  // Door block arrangement
  regular: "00000 00000 00000 00000 00000",
  funnel: FUNNEL,
  cave: "01210 12321 23432 12321 01210",
  vault: FUNNEL,
  corner: "00000 01111 01222 01233 01234",
  "dual-cave-corner": "43210 34321 23432 12343 01234",
  asdjke: "00000 03333 03000 03033 03030",
  vortex: "00020 22420 04440 02422 02000",
  pitch: "44444 33333 22222 11111 00000",
  yaw: "01234 01234 01234 01234 01234",
  bar: "00000 22222 44444 22222 00000",
  onion: "00000 0...0 0...0 0...0 00000",
  "gold-play-button": "03000 03300 03330 03300 03000",
  staircase: "....0 ...01 ..012 .0123 01234",
  // Door block material
  glass:
    "wgggggggw gGGGGGGGg gGwGGGwGg gGGGGwGGg gGGGwGGGg gGGwGGGGg gGwGGGwGg gGGGGGGGg wgggggggw",
  "center-glass":
    "000000000 000000000 00ggggg00 00gGGwg00 00gGwGg00 00gwGGg00 00ggggg00 000000000 000000000",
  "glass-stripe": "00g00 00G00 00g00 00G00 00g00",
  lamp: LAMP,
  "full-lamp": "bbbbbbb bLlbLlb bllbllb bbbbbbb bLlbLlb bllbllb bbbbbbb",
  "always-on-lamp": LAMP,
  checkerboard: "0.0.0 .0.0. 0.0.0 .0.0. 0.0.0",
  "full-checkerboard": "03030 30303 03030 30303 03030",
  "sissy-bar": "..... 00000 ..... 00000 .....",
  sand: SAND,
  "redstone-block-center":
    "000000000 000000000 00RrrrR00 00rRrRr00 00rrRrr00 00rRrRr00 00RrrrR00 000000000 000000000",
  windows: "42 20",
  stargate: "hh00hh h0Gg0h 0G..g0 0g..G0 h0gG0h hh00hh",
  "full-stargate":
    "hhhh0000hhhh hhhh0000hhhh hh00GGgg00hh hh00GGgg00hh 00GGGddGgg00 00GGd..dgg00 00ggd..dGG00 00ggGddGGG00 hh00ggGG00hh hh00ggGG00hh hhhh0000hhhh hhhh0000hhhh",
  // Hallway shape
  circle: "hh000hh h00000h 0000000 0000000 0000000 h00000h hh000hh",
  triangle:
    "hhhhhhhhh hhhhhhhhh hhhhhhhhh hhhh0hhhh hhh000hhh hh00000hh h0000000h hhhhhhhhh hhhhhhhhh",
  "right-triangle": "hhhhhhh h0hhhhh h00hhhh h000hhh h0000hh h00000h hhhhhhh",
  diamond: "hhhhhhh hhh0hhh hh000hh h00000h hh000hh hhh0hhh hhhhhhh",
  banana: "hhhhhhh hhhhh0h hhhh00h hhh000h hh000hh h000hhh hhhhhhh",
  // Hallway material
  "full-tnt": "ttttttt ttttttt TTTTTTT TkTkTkT TTTTTTT ttttttt ttttttt",
  "semi-tnt":
    "00000000000 00000000000 00ttttttt00 00ttttttt00 00TTTTTTT00 00TkTkTkT00 00TTTTTTT00 00ttttttt00 00ttttttt00 00000000000 00000000000",
  carpet: "h00000h h00000h h00000h h00000h hccccch hccccch hhhhhhh",
  rail: "000I000I000 00nInnnIn00 000I000I000 00nInnnIn00 000I000I000 00nInnnIn00 000I000I000 00nInnnIn00 000I000I000 00nInnnIn00 000I000I000",
  "dual-rail":
    "0I0I000I0I0 nInIn0nInIn 0I0I000I0I0 nInIn0nInIn 0I0I000I0I0 nInIn0nInIn 0I0I000I0I0 nInIn0nInIn 0I0I000I0I0 nInIn0nInIn 0I0I000I0I0",
  "hidden-lamp": LAMP,
  "hidden-sand": SAND,
  // Modifiers
  iris: "00000 00000 00.00 00000 00000",
};

/** What a drawing can't show, as a symbol on its corner. */
export type PatternMark = "hidden" | "dual" | "always-on";
const MARKS: Record<string, PatternMark> = {
  "hidden-lamp": "hidden",
  "hidden-sand": "hidden",
  vault: "dual",
  "dual-cave-corner": "dual",
  "always-on-lamp": "always-on",
};

/** A pattern's drawing as one path for each color, or undefined for a pattern without one. */
export function patternDrawing(slug: string) {
  const rows = DRAWINGS[slug]?.split(" ");
  if (rows === undefined) return undefined;
  const paths = new Map<string, string>();
  for (const [y, row] of rows.entries())
    for (const { 0: run, index: x } of row.matchAll(/(.)\1*/g)) {
      const color = PALETTE[run.charAt(0)] ?? "none";
      paths.set(color, `${paths.get(color) ?? ""}M${x} ${y}h${run.length}v1h-${run.length}z`);
    }
  return { size: rows.length, paths: [...paths], mark: MARKS[slug] };
}
