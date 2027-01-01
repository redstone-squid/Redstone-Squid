<script lang="ts">
  import { isEqual, uniqBy } from "es-toolkit";
  import { untrack } from "svelte";
  import * as m from "@/locales/messages.gen";
  import ListField from "@/ui/forms/ListField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import { readMovements, type DraftMovement, type FieldValue } from "./draft-form";

  /**
   * The ways a flying machine moves, a row each. An empty axis counts as 0. Rows that don't make
   * a movement stay here and are not sent; the error shows once the submitter leaves the field.
   */
  type Props = {
    label: string;
    hint?: string;
    error?: string;
    disabled?: boolean;
    value: FieldValue;
    max?: number;
    onedit: (movements: DraftMovement[]) => void;
    onerror: (message: string) => void;
  };
  let { label, hint, error, disabled = false, value, max, onedit, onerror }: Props = $props();

  const KEYS = ["x", "y", "z", "cycle", "push", "pinhole"] as const;
  type Row = Record<(typeof KEYS)[number], string>;
  const blank = (): Row => ({ x: "", y: "", z: "", cycle: "", push: "", pinhole: "" });
  const rows = (movements: DraftMovement[]): Row[] =>
    movements.length === 0
      ? [blank()]
      : movements.map(({ displacement: [x, y, z], cycle_time, push_limit, pinhole_size }) => ({
          x: String(x),
          y: String(y),
          z: String(z),
          cycle: String(cycle_time),
          push: String(push_limit ?? ""),
          pinhole: String(pinhole_size ?? ""),
        }));
  let items = $state<Row[]>(untrack(() => rows(readMovements(value))));
  let typing = $state(false);

  /** The row's movement, or null when it isn't one. */
  function read(row: Row): DraftMovement | null {
    const [x, y, z] = [row.x, row.y, row.z].map((text) => {
      const blocks = text.trim().replace("−", "-");
      if (blocks === "") return 0;
      // Adding 0 turns -0 into 0.
      return /^[-+]?\d{1,9}$/.test(blocks) ? Number(blocks) + 0 : NaN;
    }) as [number, number, number];
    const cycle = row.cycle.trim().replace(/^0+/, "");
    const facts = [row.push, row.pinhole].map((text) => text.trim());
    if ([x, y, z].some(Number.isNaN) || (x === 0 && y === 0 && z === 0)) return null;
    if (!/^\d{1,1000}$/.test(cycle)) return null;
    if (!facts.every((text) => text === "" || /^[1-9]\d{0,8}$/.test(text))) return null;
    const [push_limit, pinhole_size] = facts.map((text) => (text === "" ? null : Number(text)));
    return {
      displacement: [x, y, z],
      cycle_time: Number.isSafeInteger(Number(cycle)) ? Number(cycle) : cycle,
      push_limit: push_limit ?? null,
      pinhole_size: pinhole_size ?? null,
    };
  }
  const filled = () => items.filter((row) => KEYS.some((key) => row[key].trim() !== ""));
  const movements = () => filled().map(read);

  // Follow movements saved elsewhere, such as measured ones, but keep a row that can't be sent yet.
  $effect(() => {
    const saved = readMovements(value);
    untrack(() => {
      const current = movements();
      if (!current.includes(null) && !isEqual(current, saved)) items = rows(saved);
    });
  });

  function changed(): void {
    const all = movements();
    const valid = all.filter((movement) => movement !== null);
    if (valid.length < all.length) onerror(m.draftMovementInvalid());
    else if (
      uniqBy(valid, ({ displacement, cycle_time }) => `${displacement.join()}/${cycle_time}`)
        .length < valid.length
    )
      onerror(m.draftMovementRepeated());
    else onedit(valid);
  }
</script>

{#snippet number(row: Row, key: keyof Row, label: string, extra: object = {})}
  <TextField
    {label}
    inputmode="numeric"
    autocomplete="off"
    width="full"
    class="min-w-0 flex-1 basis-40"
    {disabled}
    bind:value={row[key]}
    oninput={() => {
      typing = true;
      changed();
    }}
    {...extra}
  />
{/snippet}

<div onfocusout={() => (typing = false)}>
  <ListField
    {label}
    {hint}
    error={typing ? undefined : error}
    {max}
    bind:items={
      () => items,
      (next) => {
        const removed = next.length < items.length;
        items = next;
        if (removed) changed();
      }
    }
    newItem={blank}
    labels={{
      add: m.draftMovementAdd(),
      remove: (row) => m.draftLinkRemove({ row }),
      rowLabel: (n) => m.draftMovementRow({ n }),
      removed: (n) => m.draftMovementRemoved({ n }),
    }}
  >
    {#snippet row(item)}
      <Layout pattern="cluster" align="start" wrap={false}>
        <!-- A phone's numeric keyboard has no minus sign. -->
        {#each ["x", "y", "z"] as const as axis (axis)}
          {@render number(item, axis, axis.toUpperCase(), {
            detail: m.draftUnitBlocks(),
            inputmode: "text",
            placeholder: "0",
          })}
        {/each}
      </Layout>
      <!-- A label that wraps pushes its own input down, so the inputs line up at the bottom. -->
      <Layout pattern="cluster" align="end">
        {@render number(item, "cycle", m.draftMovementCycle(), { suffix: m.draftUnitGameTicks() })}
        {@render number(item, "push", m.buildPushLimit(), { detail: m.draftOptional() })}
        {@render number(item, "pinhole", m.buildPinholeSize(), {
          detail: m.draftOptional(),
          help: {
            label: m.draftHelpAbout({ label: m.buildPinholeSize() }),
            text: m.draftMovementPinholeHelp(),
          },
        })}
      </Layout>
    {/snippet}
  </ListField>
</div>
