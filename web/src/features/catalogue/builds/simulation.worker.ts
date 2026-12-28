import type { SimulationDiff } from "@openschematic/renderer";
import { Schematic, TickSettleMode, TickSimulation } from "nucleation";
import type { Position, SimulationCommand, SimulationInput, SimulationReply } from "./simulation";

/**
 * Runs Nucleation's tick engine for `Simulation`, answering every command in order. It says when it is
 * ready, because it misses anything sent before Nucleation has loaded.
 *
 * The engine counts blocks from the corner of the schematic's bounding box, while the renderer
 * keeps the schematic's own coordinates, so every position is shifted by that corner.
 */

type Change = { pos: Position; from: string; to: string };
type Direction = keyof typeof OPPOSITE;
type Flight = {
  to: Position;
  state: string;
  carried: string;
  /** The way the block travels, which is opposite to the piston's facing while it retracts. */
  dir: Direction;
  extending: boolean;
  started: number;
  lands: number;
  source_piston: boolean;
};
type Entities = {
  items: { id: number; item: string; pos: Position }[];
  minecarts: { id: number; kind: string; pos: Position; yaw: number }[];
};

type Container = { nbt: { Items?: { List?: { Compound?: { id?: { String?: string } } }[] } } };

const OPPOSITE = {
  north: "south",
  south: "north",
  east: "west",
  west: "east",
  up: "down",
  down: "up",
} as const;

const INPUT = /^minecraft:(?:(lever)|\w+_button)(?:\[|$)/;

function blockState(descriptor: string): { name: string; properties: Record<string, string> } {
  const [name = "", properties = ""] = descriptor.split(/[[\]]/);
  return {
    name,
    properties: Object.fromEntries(
      properties
        .split(",")
        .filter(Boolean)
        .map((property) => property.split("=") as [string, string]),
    ),
  };
}

/** The item types in a schematic's containers, which it may drop. */
function containedItems(schematic: Schematic): string[] {
  const containers = JSON.parse(schematic.getAllBlockEntitiesJson()) as Container[];
  const items = containers.flatMap(({ nbt }) => nbt.Items?.List ?? []);
  return [...new Set(items.flatMap(({ Compound }) => Compound?.id?.String ?? []))];
}

class Engine {
  readonly items: string[];
  readonly #simulation: TickSimulation;
  readonly #corner: Position;
  readonly #start: number;
  /** The starting state of every block that has changed since. */
  readonly #original = new Map<string, { pos: Position; to: string }>();
  #entities = new Set<string>();

  constructor(bytes: Uint8Array) {
    const schematic = Schematic.fromData([...bytes]);
    const [x, y, z] = JSON.parse(schematic.boundingBoxJson()) as Position;
    this.#corner = [x, y, z];
    this.items = containedItems(schematic);
    // `InWorld` keeps the saved state; the other modes place the blocks afresh, which can
    // trigger the build. Dust updates its neighbours in an order that depends on the origin.
    this.#simulation = TickSimulation.fromSchematic(schematic, TickSettleMode.InWorld, x, y, z, "");
    this.#start = this.#simulation.checkpoint();
  }

  inputs(): SimulationInput[] {
    const blocks = JSON.parse(this.#simulation.worldSnapshotJson()) as {
      pos: Position;
      state: string;
    }[];
    return blocks.flatMap(({ pos, state }) => {
      const match = INPUT.exec(state);
      return match
        ? [{ kind: match[1] === "lever" ? "lever" : "button", position: this.#shift(pos, 1) }]
        : [];
    });
  }

  step(): void {
    this.#simulation.step();
  }

  use(position: Position): void {
    this.#simulation.useBlock(...this.#shift(position, -1));
  }

  /** Return to the starting state, and what that changes. */
  reset(): SimulationDiff {
    this.#simulation.restore(this.#start);
    const blocks = this.#original.values().toArray();
    this.#original.clear();
    return this.#diff(blocks);
  }

  /** What changed since the last call. */
  changes(): SimulationDiff {
    const changes = JSON.parse(this.#simulation.changesJson()) as Change[];
    // The log otherwise grows for as long as the simulation runs.
    this.#simulation.clearChanges();
    const latest = new Map<string, { pos: Position; to: string }>();
    for (const { pos, from, to } of changes) {
      const key = pos.join();
      if (!this.#original.has(key)) this.#original.set(key, { pos, to: from });
      latest.set(key, { pos, to });
    }
    return this.#diff(latest.values().toArray());
  }

  /** Why the engine stopped, or an empty string while it can continue. */
  refusal(): string {
    return this.#simulation.refusalDetail();
  }

  #diff(blocks: { pos: Position; to: string }[]): SimulationDiff {
    const setBlocks: SimulationDiff["setBlocks"] = [];
    const removedBlocks: SimulationDiff["removedBlocks"] = [];
    for (const { pos, to } of blocks) {
      const [x, y, z] = this.#shift(pos, 1);
      if (to === "minecraft:air") removedBlocks.push({ x, y, z });
      else setBlocks.push({ x, y, z, ...blockState(to) });
    }
    const entities = this.#movingEntities();
    const ids = new Set(entities.map(({ id }) => id));
    const removedEntityIds = [...this.#entities].filter((id) => !ids.has(id));
    this.#entities = ids;
    return {
      setBlocks,
      removedBlocks,
      movingPistons: this.#movingPistons(),
      entities,
      removedEntityIds,
    };
  }

  #movingPistons(): SimulationDiff["movingPistons"] {
    const now = this.#simulation.tickCount();
    const flights = JSON.parse(this.#simulation.movingBlocksJson()) as Flight[];
    return flights.map((flight) => {
      const progress = (tick: number) =>
        Math.min(1, Math.max(0, (tick - flight.started) / (flight.lands - flight.started)));
      const [x, y, z] = this.#shift(flight.to, 1);
      // The renderer draws a retracting piston's head itself, from the piston that lands.
      const retracting = flight.source_piston && !flight.extending;
      return {
        x,
        y,
        z,
        movedState: blockState(retracting ? flight.state : flight.carried),
        // The renderer wants the piston's facing.
        direction: flight.extending ? flight.dir : OPPOSITE[flight.dir],
        extending: flight.extending,
        isSourcePiston: flight.source_piston,
        progress: progress(now),
        progressO: progress(now - 1),
      };
    });
  }

  #movingEntities(): SimulationDiff["entities"] {
    // Some doors rely on minecarts with a NaN velocity. The engine simulates them, but writes the
    // NaN as is, which is not JSON:
    // https://github.com/Schem-at/Nucleation/issues/86
    const json = this.#simulation
      .itemEntitiesJson()
      .replaceAll(/(?<=[[,:])(?:NaN|-?inf)\b/g, "null");
    const { items, minecarts } = JSON.parse(json) as Entities;
    return [
      ...items.map(({ id, item, pos }) => ({
        id: `simulated-item-${id}`,
        type: "minecraft:item",
        position: this.#shift(pos, 1),
        properties: { item },
      })),
      ...minecarts.map(({ id, kind, pos, yaw }) => ({
        id: `simulated-minecart-${id}`,
        type: kind,
        position: this.#shift(pos, 1),
        properties: { yRot: String(yaw) },
      })),
    ];
  }

  #shift([x, y, z]: Position, sign: 1 | -1): Position {
    const [cornerX, cornerY, cornerZ] = this.#corner;
    return [x + sign * cornerX, y + sign * cornerY, z + sign * cornerZ];
  }
}

let engine: Engine | undefined;

function run(command: SimulationCommand): SimulationReply {
  if (command.type === "load") {
    try {
      engine = new Engine(command.bytes);
    } catch {
      return { unsupported: true };
    }
    return { inputs: engine.inputs(), items: engine.items, diff: engine.changes(), stopped: false };
  }
  if (engine === undefined) throw new Error("The simulation is not loaded.");
  if (command.type === "reset") return { diff: engine.reset(), stopped: false };
  if (command.type === "use") engine.use(command.position);
  else engine.step();
  return { diff: engine.changes(), stopped: engine.refusal() !== "" };
}

addEventListener("message", ({ data }: MessageEvent<SimulationCommand>) => {
  postMessage(run(data));
});

postMessage({ ready: true } satisfies SimulationReply);
