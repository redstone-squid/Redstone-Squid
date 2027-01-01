<script lang="ts">
  import { isEqual } from "es-toolkit";
  import { untrack } from "svelte";
  import type { Launch, LaunchStep } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import ListField from "@/ui/forms/ListField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
   * How to start a flying machine: a list of steps, and another list for each other way. An empty
   * axis or time counts as 0, and a way without steps is left out. `onedit` gets null while a step
   * isn't valid; the error shows once the submitter leaves the field.
   */
  type Props = {
    value: Launch[];
    disabled?: boolean;
    onedit: (launches: Launch[] | null) => void;
  };
  let { value, disabled = false, onedit }: Props = $props();

  // Mirrors the limits in `squid/core/schematics/domain/flight.py`.
  const MAX_LAUNCHES = 32;
  const MAX_STEPS = 256;
  const MAX_TICKS = 6000;
  const MAX_DISTANCE = 1024;

  const NUMBERS = ["x", "y", "z", "tick", "duration"] as const;
  type Row = Record<(typeof NUMBERS)[number], string> & { action: LaunchStep["action"] };
  const blank = (): Row => ({ action: "update", x: "", y: "", z: "", tick: "", duration: "" });
  const rows = (launches: Launch[]): Row[][] =>
    launches.length === 0
      ? [[blank()]]
      : launches.map(({ steps }) =>
          steps.map(({ action, position: [x, y, z], tick, duration }) => ({
            action,
            x: String(x),
            y: String(y),
            z: String(z),
            tick: String(tick),
            duration: String(duration ?? ""),
          })),
        );
  let ways = $state<Row[][]>(untrack(() => rows(value)));
  let typing = $state(false);

  function whole(text: string): number {
    const digits = text.trim().replace("−", "-");
    // Adding 0 turns -0 into 0.
    return digits === "" ? 0 : /^[-+]?\d{1,9}$/.test(digits) ? Number(digits) + 0 : NaN;
  }
  /** The row's step, or null when it isn't one. */
  function read(row: Row): LaunchStep | null {
    const position: LaunchStep["position"] = [whole(row.x), whole(row.y), whole(row.z)];
    const tick = whole(row.tick);
    const power = row.action === "power";
    const duration = power ? whole(row.duration) : 0;
    if (!position.every((blocks) => Math.abs(blocks) <= MAX_DISTANCE)) return null;
    if (power && row.duration.trim() === "") return null;
    if (!(tick >= 0 && duration >= 0 && tick + duration < MAX_TICKS)) return null;
    return { action: row.action, tick, position, duration: power ? duration : null };
  }
  function launches(): Launch[] | null {
    const steppedWays = ways
      .map((way) => way.filter((row) => NUMBERS.some((key) => row[key].trim() !== "")).map(read))
      .filter((steps) => steps.length > 0);
    return steppedWays.some((steps) => steps.includes(null))
      ? null
      : steppedWays.map((steps) => ({ steps: steps.filter((step) => step !== null) }));
  }
  const invalid = $derived(launches() === null);

  // Follow launches saved elsewhere, but keep a step that can't be sent yet.
  $effect(() => {
    const saved = value;
    untrack(() => {
      const current = launches();
      if (current !== null && !isEqual(current, saved)) ways = rows(saved);
    });
  });

  function changed(): void {
    typing = true;
    onedit(launches());
  }
</script>

{#snippet number(row: Row, key: (typeof NUMBERS)[number], label: string, extra: object = {})}
  <TextField
    {label}
    inputmode="numeric"
    autocomplete="off"
    width="full"
    class="min-w-0 flex-1 basis-32"
    placeholder="0"
    {disabled}
    bind:value={row[key]}
    oninput={changed}
    {...extra}
  />
{/snippet}

<div onfocusout={() => (typing = false)}>
  <Layout pattern="stack">
    {#each { length: ways.length }, way (way)}
      <ListField
        label={ways.length === 1 ? m.draftLaunchSteps() : m.buildLaunchWay({ n: way + 1 })}
        hint={way === 0 ? m.draftLaunchHint() : undefined}
        error={way === ways.length - 1 && invalid && !typing ? m.draftLaunchInvalid() : undefined}
        max={MAX_STEPS}
        bind:items={
          () => ways[way] ?? [],
          (next) => {
            const removed = next.length < (ways[way]?.length ?? 0);
            ways[way] = next;
            if (removed) onedit(launches());
          }
        }
        newItem={blank}
        labels={{
          add: m.draftLaunchStepAdd(),
          remove: (row) => m.draftLinkRemove({ row }),
          rowLabel: (n) => m.draftLaunchStep({ n }),
          removed: (n) => m.draftLaunchStepRemoved({ n }),
        }}
      >
        {#snippet row(item)}
          <SelectField
            label={m.draftLaunchAction()}
            {disabled}
            options={[
              { value: "update", label: m.draftLaunchUpdate() },
              { value: "power", label: m.draftLaunchPower() },
            ]}
            bind:value={item.action}
            onchange={changed}
          />
          <Layout pattern="cluster" align="start" wrap={false}>
            <!-- A phone's numeric keyboard has no minus sign. -->
            {#each ["x", "y", "z"] as const as axis (axis)}
              {@render number(item, axis, axis.toUpperCase(), { inputmode: "text" })}
            {/each}
          </Layout>
          <Layout pattern="cluster" align="end">
            {@render number(item, "tick", m.draftLaunchTick(), { suffix: m.draftUnitGameTicks() })}
            {#if item.action === "power"}
              {@render number(item, "duration", m.draftLaunchDuration(), {
                suffix: m.draftUnitGameTicks(),
                placeholder: undefined,
              })}
            {/if}
          </Layout>
        {/snippet}
      </ListField>
    {/each}
    {#if ways.length < MAX_LAUNCHES}
      <div>
        <Button size="sm" variant="quiet" {disabled} onclick={() => (ways = [...ways, [blank()]])}
          >{m.draftLaunchWayAdd()}</Button
        >
      </div>
    {/if}
  </Layout>
</div>
