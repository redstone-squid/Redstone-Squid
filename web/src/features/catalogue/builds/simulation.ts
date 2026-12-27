import type { SimulationDiff } from "@openschematic/renderer";

export type Position = [x: number, y: number, z: number];

/** A lever or button, which a visitor can use. */
export type SimulationInput = { kind: "lever" | "button"; position: Position };

export type SimulationCommand =
  | { type: "load"; bytes: Uint8Array }
  | { type: "step" }
  | { type: "use"; position: Position }
  | { type: "reset" };

/** `stopped` means the build did something the engine cannot simulate; only a reset helps. */
export type SimulationFrame = { diff: SimulationDiff; stopped: boolean };
/** `items` are the item types in the build's containers. */
export type LoadedSimulation = SimulationFrame & { inputs: SimulationInput[]; items: string[] };
export type SimulationReply =
  { ready: true } | { unsupported: true } | SimulationFrame | LoadedSimulation;

/** The build has a block or entity that the engine cannot simulate. */
export class UnsupportedBuildError extends Error {}

/** A build simulated in its own worker. Positions are the schematic's own, as the renderer's. */
export class Simulation {
  readonly #worker = new Worker(new URL("./simulation.worker.ts", import.meta.url), {
    type: "module",
  });
  /** The worker answers in order. */
  readonly #waiting: PromiseWithResolvers<SimulationReply>[] = [];
  /** Commands sent while the worker is still loading WebAssembly would be lost. */
  readonly #ready = this.#nextReply();

  /** `onError` runs when the engine cannot load or crashes. Replies then never arrive. */
  constructor(onError: () => void) {
    this.#worker.addEventListener("message", ({ data }: MessageEvent<SimulationReply>) => {
      this.#waiting.shift()?.resolve(data);
    });
    this.#worker.addEventListener("error", onError);
  }

  /** Load a schematic. Rejects with `UnsupportedBuildError` if it cannot be simulated. */
  async load(bytes: Uint8Array): Promise<LoadedSimulation> {
    await this.#ready;
    const frame = await this.#send({ type: "load", bytes });
    if (!("inputs" in frame)) throw new Error("The worker answered out of order.");
    return frame;
  }

  /** Advance one game tick. */
  step(): Promise<SimulationFrame> {
    return this.#send({ type: "step" });
  }

  use(position: Position): Promise<SimulationFrame> {
    return this.#send({ type: "use", position });
  }

  reset(): Promise<SimulationFrame> {
    return this.#send({ type: "reset" });
  }

  close(): void {
    this.#worker.terminate();
  }

  async #send(command: SimulationCommand): Promise<SimulationFrame | LoadedSimulation> {
    const reply = this.#nextReply();
    this.#worker.postMessage(command);
    const frame = await reply;
    if ("unsupported" in frame) throw new UnsupportedBuildError();
    if ("ready" in frame) throw new Error("The worker answered out of order.");
    return frame;
  }

  #nextReply(): Promise<SimulationReply> {
    const reply = Promise.withResolvers<SimulationReply>();
    this.#waiting.push(reply);
    return reply.promise;
  }
}
