<script lang="ts">
  import { isEqual } from "es-toolkit";
  import { untrack } from "svelte";
  import { SvelteMap, SvelteSet } from "svelte/reactivity";
  import type {
    DoorExpansionReview,
    ExpansionFormulas,
    ExpansionVariant,
    ExpansionParameter,
    ExpansionTiming,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { recordFactLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import ListField from "@/ui/forms/ListField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import type { FieldValue } from "./draft-form";
  import {
    OPENING_AXES,
    PARAMETER_NAME,
    variantsOf,
    freeName,
    parametersOf,
    rangeProblem,
    readAxis,
    readExpansion,
    startRange,
    type OpeningEdit,
    timingsOf,
    withAxis,
    type AdjustableAxis,
    type Opening,
    type OpeningAxis,
  } from "./expansion";

  /**
   * Other sizes a door can be built at. Each opening axis is fixed or adjustable through a
   * range; formulas, variants and their timings sit under a disclosure, and the source's own
   * words are shown but not edited. Every change saves the whole document, and `review` reports
   * the title it gives and whether it covers the measured opening.
   */
  type Props = {
    label: string;
    error?: string;
    disabled?: boolean;
    value: FieldValue;
    /** The door's measured opening, from the size fields. */
    measured: Opening;
    review: (expansion: ExpansionFormulas, opening: Opening) => Promise<DoorExpansionReview>;
    onedit: (expansion: OpeningEdit | null) => void;
    onerror: (message: string | null) => void;
  };
  let {
    label,
    error,
    disabled = false,
    value,
    measured,
    review,
    onedit,
    onerror,
  }: Props = $props();

  const doc = $derived(readExpansion(value));
  const branches = $derived(variantsOf(doc));
  /** Inputs whose text can't be saved, by input key. */
  const problems = new SvelteMap<string, string>();

  const axisLabels = {
    width: m.draftExpansionWidth,
    height: m.draftExpansionHeight,
    depth: m.draftExpansionDepth,
  } satisfies Record<OpeningAxis, () => string>;
  const buildLabels = {
    width: m.draftExpansionBuildWidth,
    height: m.draftExpansionBuildHeight,
    depth: m.draftExpansionBuildDepth,
  } satisfies Record<OpeningAxis, () => string>;
  const methods = [
    "opening",
    "opening_visible",
    "opening_reset",
    "closing",
    "closing_visible",
    "closing_reset",
  ] as const satisfies ExpansionTiming["method"][];
  const units = [
    { value: "game_tick", label: m.draftUnitGameTicks() },
    { value: "redstone_tick", label: m.draftUnitRedstoneTicks() },
    { value: "second", label: m.draftUnitSeconds() },
    { value: "unknown", label: m.draftExpansionUnitUnknown() },
  ];

  const advanced = $derived(
    branches.length > 1 ||
      OPENING_AXES.some((axis) => ["formula", "varied"].includes(readAxis(doc, axis).kind)),
  );
  // Parameters an adjustable axis shows are edited there.
  const axisParameters = $derived(
    new Set(
      OPENING_AXES.flatMap((axis) => {
        const size = readAxis(doc, axis);
        return size.kind === "adjustable" ? [size.parameter] : [];
      }),
    ),
  );
  const sourceNotes = $derived([
    ...(doc?.raw_description != null && doc.raw_description !== "" ? [doc.raw_description] : []),
    ...(doc?.evidence ?? []).map((item) => item.text),
  ]);

  function report(key: string, message: string | null): boolean {
    if (message === null) problems.delete(key);
    else problems.set(key, message);
    onerror(problems.values().next().value ?? null);
    return message === null;
  }

  /** A whole number of at least 1 from `raw`; null for blank, undefined when it isn't one. */
  function blocks(raw: string): number | null | undefined {
    const text = raw.trim();
    if (text === "") return null;
    const number = Number(text);
    return Number.isInteger(number) && number >= 1 ? number : undefined;
  }

  /** Save the document, and keep reporting any input elsewhere whose text can't be saved. */
  function save(next: ExpansionFormulas | null): void {
    onedit(next && { measured, axis_edits: {}, ...next });
    if (next === null) problems.clear();
    for (const axis of OPENING_AXES) {
      if (readAxis(next, axis).kind === "adjustable") continue;
      // Its inputs are gone, and their problems with them.
      for (const part of ["minimum", "maximum", "step", "range"])
        problems.delete(`${axis}.${part}`);
    }
    const [problem] = problems.values();
    if (problem !== undefined) onerror(problem);
  }

  function setKind(axis: OpeningAxis, index: number, kind: string): void {
    const size =
      kind === "adjustable"
        ? startRange(axis, measured[index] ?? null)
        : { kind: "fixed" as const, size: measured[index] ?? null };
    save(withAxis(doc, axis, size, measured));
  }

  function setRange(axis: OpeningAxis, size: AdjustableAxis, key: string): void {
    const problem = rangeProblem(size);
    const message =
      problem === "maximum"
        ? m.draftExpansionMaximumSmall()
        : problem === "unreachable"
          ? m.draftExpansionUnreachable()
          : null;
    if (report(key, message)) save(withAxis(doc, axis, size, measured));
  }

  function rangeNumber(
    axis: OpeningAxis,
    size: AdjustableAxis,
    part: "minimum" | "maximum" | "step",
    raw: string,
  ): void {
    const key = `${axis}.${part}`;
    const number = blocks(raw);
    if (number === undefined) return void report(key, m.draftErrorWholeNumber());
    report(key, null);
    const next = { ...size, [part]: number };
    if (part === "maximum") next.maximum_kind = number === null ? "unknown" : "finite";
    setRange(axis, next, `${axis}.range`);
  }

  function editVariant(index: number, change: Partial<ExpansionVariant>): void {
    if (!doc) return;
    save({
      ...doc,
      branches: branches.map((variant, i) => (i === index ? { ...variant, ...change } : variant)),
    });
  }

  const formula = (raw: string) => (raw.trim() === "" ? null : raw.trim());

  function addVariant(): void {
    const base = branches.at(-1) ?? {};
    // A copy describes the same build, not the source's quotes or completed sizes.
    const copy = { ...base, label: null, evidence: [], completions: [] };
    save({
      ...doc,
      branches: [...(branches.length > 0 ? branches : [{}]), copy],
    });
  }

  function removeVariant(index: number): void {
    if (!doc) return;
    save({ ...doc, branches: branches.filter((_, i) => i !== index) });
  }

  // Timings and parameters are edited as rows kept here, so a half-filled row stays on screen
  // without being sent.
  type TimingRow = ExpansionTiming;
  type ParameterRow = {
    name: string;
    meaning: string;
    minimum: string;
    maximum: string;
    step: string;
    original: ExpansionParameter | null;
  };
  const toRow = (parameter: ExpansionParameter): ParameterRow => ({
    name: parameter.name,
    meaning: parameter.meaning ?? "",
    minimum: parameter.minimum == null ? "" : String(parameter.minimum),
    maximum:
      parameter.maximum_kind === "unbounded"
        ? m.draftExpansionNoLimitValue()
        : parameter.maximum == null
          ? ""
          : String(parameter.maximum),
    step: (parameter.repeating_steps ?? []).join(", "),
    original: parameter,
  });
  const otherParameters = $derived(
    parametersOf(doc).filter((parameter) => !axisParameters.has(parameter.name)),
  );
  let parameterRows = $state<ParameterRow[]>([]);
  $effect(() => {
    const saved = otherParameters.map(toRow);
    untrack(() => {
      if (!problems.has("parameters")) parameterRows = saved;
    });
  });

  function parameterProblem(rows: ParameterRow[]): string | null {
    const taken = new SvelteSet(axisParameters);
    for (const row of rows) {
      if (row.name.trim() === "") continue;
      if (!PARAMETER_NAME.test(row.name.trim())) return m.draftExpansionNameInvalid();
      if (taken.has(row.name.trim())) return m.draftExpansionNameTaken();
      taken.add(row.name.trim());
      if (blocks(row.minimum) === undefined) return m.draftErrorWholeNumber();
      if (!isNoLimit(row.maximum) && blocks(row.maximum) === undefined)
        return m.draftExpansionLargestInvalid();
      if (row.step.split(",").some((part) => part.trim() !== "" && blocks(part) == null))
        return m.draftExpansionStepsInvalid();
    }
    return null;
  }

  const isNoLimit = (raw: string) =>
    raw.trim().toLocaleLowerCase() === m.draftExpansionNoLimitValue().toLocaleLowerCase();

  function saveParameters(rows: ParameterRow[]): void {
    parameterRows = rows;
    if (!report("parameters", parameterProblem(rows))) return;
    const edited = rows
      .filter((row) => row.name.trim() !== "")
      .map((row): ExpansionParameter => {
        const steps = row.step
          .split(",")
          .map((part) => blocks(part))
          .filter((step): step is number => step != null);
        const maximum = isNoLimit(row.maximum) ? null : (blocks(row.maximum) ?? null);
        return {
          ...row.original,
          name: row.name.trim(),
          meaning: row.meaning.trim() === "" ? null : row.meaning.trim(),
          minimum: blocks(row.minimum) ?? null,
          maximum_kind: isNoLimit(row.maximum)
            ? "unbounded"
            : maximum === null
              ? "unknown"
              : "finite",
          maximum,
          initial_steps: steps.length > 0 ? [] : null,
          repeating_steps: steps.length > 0 ? steps : null,
        };
      });
    const kept = parametersOf(doc).filter((parameter) => axisParameters.has(parameter.name));
    save({ ...doc, parameters: [...kept, ...edited] });
  }

  const filled = (rows: TimingRow[]) => rows.filter((row) => row.expression.trim() !== "");
  const timingKey = (rows: TimingRow[]) =>
    rows.map(({ method, expression, unit }) => [method, expression, unit ?? null]);
  let timingRows = $state<TimingRow[][]>([]);
  $effect(() => {
    const saved = branches.map(timingsOf);
    untrack(() => {
      timingRows = saved.map((rows, index) => {
        const kept = timingRows[index] ?? [];
        return isEqual(timingKey(filled(kept)), timingKey(rows)) ? kept : rows;
      });
    });
  });

  function saveTimings(index: number, rows: TimingRow[]): void {
    const variant = branches[index];
    if (!variant) return;
    timingRows[index] = rows;
    // Timings the server couldn't type stay as they were.
    const untyped = (variant.timings ?? []).filter(
      (timing) => !timingsOf(variant).includes(timing as ExpansionTiming),
    );
    editVariant(index, {
      timings: [...filled(rows), ...untyped],
    });
  }

  // The review follows the saved document; only the latest answer is shown.
  let reviewed = $state<DoorExpansionReview | null>(null);
  let failed = $state(false);
  let asked = 0;
  $effect(() => {
    const current = doc;
    const opening: Opening = [...measured];
    if (current?.axis_edits) return;
    if (current === null) {
      reviewed = null;
      return;
    }
    const id = ++asked;
    const timer = setTimeout(() => {
      review($state.snapshot(current), opening).then(
        (result) => {
          if (id === asked) [reviewed, failed] = [result, false];
        },
        () => {
          if (id === asked) failed = true;
        },
      );
    }, 300);
    return () => clearTimeout(timer);
  });

  const sampleNotices = {
    supported: { tone: "success", text: m.draftExpansionSampleSupported },
    outside_domain: { tone: "warning", text: m.draftExpansionSampleOutside },
    unresolved: { tone: "info", text: m.draftExpansionSampleUnresolved },
    unmapped: { tone: "warning", text: m.draftExpansionSampleUnmapped },
  } as const;

  /** Name the input a diagnostic path such as `branches[1].timings[0]` points at. */
  function place(path: string): string {
    const match = /^(branches|parameters)\[(\d+)\]\.?([a-z_]*)/.exec(path);
    if (!match) return path;
    const number = Number(match[2]) + 1;
    if (match[1] === "parameters") return m.draftExpansionPathParameter({ number });
    const fields: Record<string, () => string> = {
      opening_width: m.draftExpansionOpeningWidth,
      opening_height: m.draftExpansionOpeningHeight,
      opening_depth: m.draftExpansionOpeningDepth,
      domain: m.draftExpansionCondition,
      volume: m.draftExpansionVolume,
      timings: m.draftExpansionTimings,
      build_dimensions: m.draftExpansionBuildSize,
    };
    const field = fields[match[3] ?? ""]?.() ?? match[3] ?? "";
    return m.draftExpansionPathVariant({ number, field });
  }
</script>

<FieldGroup {label} {error} {disabled}>
  {#each OPENING_AXES as axis, index (axis)}
    {@const size = readAxis(doc, axis)}
    <FieldGroup label={axisLabels[axis]()} compound>
      {#if size.kind === "fixed" || size.kind === "adjustable"}
        <SegmentedControl
          mode="radio"
          label={m.draftExpansionAxisKind({ axis: axisLabels[axis]() })}
          name={`expansion-${axis}`}
          {disabled}
          value={size.kind}
          items={[
            { value: "fixed", label: m.draftExpansionFixed() },
            { value: "adjustable", label: m.draftExpansionAdjustable() },
          ]}
          onchange={(kind) => setKind(axis, index, kind)}
        />
        {#if size.kind === "fixed" && size.size !== null && doc !== null}
          <Text size="sm" tone="muted">{m.draftExpansionFixedAt({ size: size.size })}</Text>
        {/if}
        {#if size.kind === "adjustable"}
          <Layout pattern="cluster" align="start">
            <TextField
              label={m.draftExpansionFrom()}
              width="sm"
              inputmode="numeric"
              suffix={m.draftUnitBlocks()}
              {disabled}
              error={problems.get(`${axis}.minimum`)}
              value={size.minimum ?? ""}
              onchange={(event) => rangeNumber(axis, size, "minimum", event.currentTarget.value)}
            />
            {#if size.maximum_kind !== "unbounded"}
              <TextField
                label={m.draftExpansionTo()}
                hint={m.draftExpansionToHint()}
                width="sm"
                inputmode="numeric"
                suffix={m.draftUnitBlocks()}
                {disabled}
                error={problems.get(`${axis}.maximum`)}
                value={size.maximum ?? ""}
                onchange={(event) => rangeNumber(axis, size, "maximum", event.currentTarget.value)}
              />
            {/if}
            <TextField
              label={m.draftExpansionStep()}
              width="sm"
              inputmode="numeric"
              suffix={m.draftUnitBlocks()}
              {disabled}
              error={problems.get(`${axis}.step`)}
              value={size.step ?? ""}
              onchange={(event) => rangeNumber(axis, size, "step", event.currentTarget.value)}
            />
          </Layout>
          <CheckField
            label={m.draftExpansionNoLimit()}
            {disabled}
            checked={size.maximum_kind === "unbounded"}
            onchange={(event) =>
              setRange(
                axis,
                {
                  ...size,
                  maximum_kind: event.currentTarget.checked === true ? "unbounded" : "unknown",
                  maximum: null,
                },
                `${axis}.range`,
              )}
          />
          {#if problems.get(`${axis}.range`)}
            <Text size="sm" tone="danger">{problems.get(`${axis}.range`)}</Text>
          {/if}
        {/if}
      {:else}
        <Text size="sm" tone="muted"
          >{size.kind === "formula"
            ? m.draftExpansionFollowsFormula({ expression: size.expression })
            : m.draftExpansionVaries()}</Text
        >
      {/if}
    </FieldGroup>
  {/each}

  {#if doc && (reviewed !== null || failed)}
    <Layout pattern="stack" gap="xs" aria-live="polite">
      {#if failed}
        <Text size="sm" tone="muted">{m.draftExpansionReviewFailed()}</Text>
      {:else if reviewed}
        {#if reviewed.title}
          <Text size="sm">{m.draftExpansionTitle({ title: reviewed.title })}</Text>
        {/if}
        {#if reviewed.sample}
          {@const notice = sampleNotices[reviewed.sample]}
          <Notice tone={notice.tone}>{notice.text()}</Notice>
        {/if}
        {#each reviewed.diagnostics as issue (`${issue.path}:${issue.code}`)}
          <Text size="sm" tone="muted"
            >{m.draftExpansionDiagnostic({ place: place(issue.path) })}</Text
          >
        {/each}
      {/if}
    </Layout>
  {/if}

  <Disclosure summary={m.draftExpansionFormulas()} open={advanced}>
    <Layout pattern="stack">
      <Text size="sm" tone="muted">{m.draftExpansionFormulasHint()}</Text>
      {#each branches as variant, index (index)}
        <FieldGroup label={m.draftExpansionVariant({ number: index + 1 })}>
          {#if branches.length > 1}
            <TextField
              label={m.draftExpansionVariantName()}
              width="md"
              {disabled}
              value={variant.label ?? ""}
              onchange={(event) =>
                editVariant(index, { label: formula(event.currentTarget.value) })}
            />
          {/if}
          <Layout pattern="cluster" align="start">
            {#each OPENING_AXES as axis (axis)}
              <TextField
                label={axisLabels[axis]()}
                width="sm"
                {disabled}
                value={variant[`opening_${axis}`] ?? ""}
                onchange={(event) =>
                  editVariant(index, { [`opening_${axis}`]: formula(event.currentTarget.value) })}
              />
            {/each}
          </Layout>
          <TextField
            label={m.draftExpansionCondition()}
            hint={m.draftExpansionConditionHint()}
            width="md"
            {disabled}
            value={variant.domain ?? ""}
            onchange={(event) => editVariant(index, { domain: formula(event.currentTarget.value) })}
          />
          <Layout pattern="cluster" align="start">
            {#each OPENING_AXES as axis (axis)}
              <TextField
                label={buildLabels[axis]()}
                width="sm"
                {disabled}
                value={variant.build_dimensions?.[axis] ?? ""}
                onchange={(event) => {
                  const raw = event.currentTarget.value.trim();
                  const parsed = blocks(raw);
                  editVariant(index, {
                    build_dimensions: {
                      ...variant.build_dimensions,
                      [axis]: raw === "" ? null : (parsed ?? raw),
                    },
                  });
                }}
              />
            {/each}
            <TextField
              label={m.draftExpansionVolume()}
              width="sm"
              {disabled}
              value={variant.volume ?? ""}
              onchange={(event) =>
                editVariant(index, { volume: formula(event.currentTarget.value) })}
            />
          </Layout>
          <ListField
            label={m.draftExpansionTimings()}
            newItem={(): TimingRow => ({ method: "opening", expression: "", unit: "game_tick" })}
            labels={{
              add: m.draftExpansionAddTiming(),
              remove: (row) => m.draftExpansionRemoveRow({ row }),
              rowLabel: (n) => m.draftExpansionTimingRow({ n }),
              removed: (n) => m.draftExpansionTimingRemoved({ n }),
            }}
            bind:items={() => timingRows[index] ?? [], (rows) => saveTimings(index, rows)}
          >
            {#snippet row(timing: TimingRow)}
              <Layout pattern="cluster" align="start">
                <SelectField
                  label={m.draftExpansionTimingKind()}
                  options={methods.map((method) => ({
                    value: method,
                    label: recordFactLabel(method),
                  }))}
                  {disabled}
                  value={timing.method}
                  onchange={(event) => {
                    timing.method = event.currentTarget.value as TimingRow["method"];
                    saveTimings(index, timingRows[index] ?? []);
                  }}
                />
                <TextField
                  label={m.draftExpansionTimingFormula()}
                  width="sm"
                  {disabled}
                  value={timing.expression}
                  onchange={(event) => {
                    timing.expression = event.currentTarget.value.trim();
                    saveTimings(index, timingRows[index] ?? []);
                  }}
                />
                <SelectField
                  label={m.draftExpansionTimingUnit()}
                  options={units}
                  {disabled}
                  value={timing.unit ?? "unknown"}
                  onchange={(event) => {
                    timing.unit = event.currentTarget.value as TimingRow["unit"];
                    saveTimings(index, timingRows[index] ?? []);
                  }}
                />
              </Layout>
            {/snippet}
          </ListField>
          {#if branches.length > 1}
            <div>
              <InlineButton {disabled} onclick={() => removeVariant(index)}
                >{m.draftExpansionRemoveVariant({ number: index + 1 })}</InlineButton
              >
            </div>
          {/if}
        </FieldGroup>
      {/each}
      <div>
        <Button size="sm" {disabled} onclick={addVariant}>{m.draftExpansionAddVariant()}</Button>
      </div>
      <ListField
        label={m.draftExpansionParameters()}
        hint={m.draftExpansionParametersHint()}
        newItem={(): ParameterRow => ({
          name: freeName("n", new Set(parametersOf(doc).map((item) => item.name))),
          meaning: "",
          minimum: "1",
          maximum: "",
          step: "1",
          original: null,
        })}
        labels={{
          add: m.draftExpansionAddParameter(),
          remove: (row) => m.draftExpansionRemoveRow({ row }),
          rowLabel: (n) => m.draftExpansionParameterRow({ n }),
          removed: (n) => m.draftExpansionParameterRemoved({ n }),
        }}
        bind:items={() => parameterRows, saveParameters}
      >
        {#snippet row(parameter: ParameterRow)}
          <Layout pattern="cluster" align="start">
            <TextField
              label={m.draftExpansionParameterName()}
              width="xs"
              {disabled}
              value={parameter.name}
              onchange={(event) => {
                parameter.name = event.currentTarget.value;
                saveParameters(parameterRows);
              }}
            />
            <TextField
              label={m.draftExpansionParameterMeaning()}
              width="md"
              {disabled}
              value={parameter.meaning}
              onchange={(event) => {
                parameter.meaning = event.currentTarget.value;
                saveParameters(parameterRows);
              }}
            />
            {#each [["minimum", m.draftExpansionFrom()], ["maximum", m.draftExpansionTo()], ["step", m.draftExpansionSteps()]] as const as [part, partLabel] (part)}
              <TextField
                label={partLabel}
                width="xs"
                {disabled}
                value={parameter[part]}
                onchange={(event) => {
                  parameter[part] = event.currentTarget.value;
                  saveParameters(parameterRows);
                }}
              />
            {/each}
          </Layout>
        {/snippet}
      </ListField>
      {#if problems.get("parameters")}
        <Text size="sm" tone="danger">{problems.get("parameters")}</Text>
      {/if}
    </Layout>
  </Disclosure>

  {#if sourceNotes.length > 0}
    <Disclosure summary={m.draftExpansionSource()}>
      <Layout pattern="stack" gap="xs">
        {#each sourceNotes as note, index (index)}<Text size="sm" tone="muted">{note}</Text>{/each}
      </Layout>
    </Disclosure>
  {/if}

  {#if doc}
    <div>
      <InlineButton {disabled} onclick={() => save(null)}>{m.draftExpansionClear()}</InlineButton>
    </div>
  {/if}
</FieldGroup>
