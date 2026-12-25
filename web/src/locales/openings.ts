import type { CatalogueName, ComplexOpening } from "@/generated/types.gen";
import * as m from "./messages.gen";

const FORMULA_LIMIT = 40;

/** The formula if it is short, otherwise only how many there are or that it is complex. */
export function openingSummary({ configurations }: ComplexOpening): string {
  const [first, ...others] = configurations;
  if (others.length > 0) return m.buildOpeningConfigurations({ count: configurations.length });
  return first !== undefined && first.formula.length <= FORMULA_LIMIT
    ? first.formula
    : m.buildOpeningComplex();
}

/** `title`, worded from `name`, followed by the opening that name leaves out. */
export const withOpening = (name: CatalogueName, title: string): string =>
  name.opening == null
    ? title
    : m.buildTitleOpening({ title, opening: openingSummary(name.opening) });

/** A catalogue name as plain text, followed by the opening it leaves out. */
export const catalogueReference = (name: CatalogueName): string => withOpening(name, name.inline);
