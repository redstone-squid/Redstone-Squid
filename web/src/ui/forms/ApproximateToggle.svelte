<script lang="ts">
  import { cn } from "@/ui/cn";
  import { boxButtonClass } from "./styles";

  /**
   * A button at the start of a measurement's box that says whether the value is exact: "="
   * until pressed, then "≈" for an estimate. Put it in a TextField's or UnitField's `leading`, or
   * set `standalone` where it covers several boxes.
   * `label`, such as "Approximate", names it and shows on hover.
   */
  type Props = {
    label: string;
    pressed: boolean;
    disabled?: boolean;
    standalone?: boolean;
    onchange: (pressed: boolean) => void;
  };
  let { label, pressed, disabled = false, standalone = false, onchange }: Props = $props();
</script>

<button
  type="button"
  class={cn(
    boxButtonClass,
    "border-line-strong text-lg",
    standalone ? "h-control-sm w-control-sm rounded-sm border" : "w-control border-e",
    pressed && "bg-accent-soft text-accent hover:text-accent",
  )}
  aria-label={label}
  aria-pressed={pressed}
  title={label}
  {disabled}
  onclick={() => onchange(!pressed)}>{pressed ? "≈" : "="}</button
>
