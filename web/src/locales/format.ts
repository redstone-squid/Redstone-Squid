import { getLocale, type Locale } from "./locale";

// Generated message functions call these. Formatters are cached per locale and options.
const numberFormats = new Map<string, Intl.NumberFormat>();
const dateFormats = new Map<string, Intl.DateTimeFormat>();
const pluralRules = new Map<string, Intl.PluralRules>();
const listFormats = new Map<string, Intl.ListFormat>();

function cached<T>(cache: Map<string, T>, key: string, create: () => T): T {
  let value = cache.get(key);
  if (value === undefined) {
    value = create();
    cache.set(key, value);
  }
  return value;
}

export function formatNumber(
  locale: Locale,
  value: number,
  options: Intl.NumberFormatOptions = {},
): string {
  const key = `${locale}|${JSON.stringify(options)}`;
  return cached(numberFormats, key, () => new Intl.NumberFormat(locale, options)).format(value);
}

/** Write a file's size in the largest unit that keeps it at 1 or more: "842 byte", "12.4 kB". */
export function formatFileSize(bytes: number, locale: Locale = getLocale()): string {
  const units = ["byte", "kilobyte", "megabyte", "gigabyte"] as const;
  const step = Math.min(units.length - 1, Math.floor(Math.log10(Math.max(bytes, 1)) / 3));
  return formatNumber(locale, bytes / 1000 ** step, {
    style: "unit",
    unit: units[step] ?? "byte",
    maximumFractionDigits: 1,
  });
}

// In the browser the layout writes the zone the server used to <html data-time-zone>, so
// hydration formats the same text. The server reads the request; see src/server/request-locale.ts.
let readTimeZone = (): string | null => document.documentElement.dataset.timeZone ?? null;

/** Replace where the reader's time zone comes from. Only the server's request context calls this. */
export function setTimeZoneSource(read: () => string | null): void {
  readTimeZone = read;
}

/** The standard spelling of a time zone's name, or null for text that isn't one. */
export function parseTimeZone(name: string | undefined): string | null {
  if (name === undefined || name === "") return null;
  try {
    return new Intl.DateTimeFormat("en", { timeZone: name }).resolvedOptions().timeZone;
  } catch {
    return null;
  }
}

/**
 * Format a date or ISO string. A time of day shows in the reader's zone, or in UTC with a
 * "UTC" label when that is unknown. Dates alone show in UTC, so a record's date is the same
 * for everyone.
 */
export function formatDateTime(
  locale: Locale,
  value: Date | string,
  options: Intl.DateTimeFormatOptions = {},
): string {
  const zone = options.timeZone ?? (options.timeStyle === undefined ? "UTC" : readTimeZone());
  const resolved = { ...options, timeZone: zone ?? "UTC" };
  const key = `${locale}|${JSON.stringify(resolved)}`;
  const text = cached(dateFormats, key, () => new Intl.DateTimeFormat(locale, resolved)).format(
    new Date(value),
  );
  // The longer time styles name the zone themselves.
  const labelled = options.timeStyle === "long" || options.timeStyle === "full";
  return zone === null && !labelled ? `${text} UTC` : text;
}

/**
 * Format an ISO date cut short, such as "2019", "2019-03" or "2019-03-14", as precisely as it
 * is written: "2019", "March 2019", "14 March 2019". Null for any other text or an impossible day.
 */
export function formatPartialDate(text: string, locale: Locale = getLocale()): string | null {
  const match = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(text.trim());
  if (!match) return null;
  const [, yearText = "", monthText, dayText] = match;
  const [year, month, day] = [Number(yearText), Number(monthText ?? 1), Number(dayText ?? 1)];
  const date = new Date(0);
  date.setUTCFullYear(year, month - 1, day); // Date.UTC would read years before 100 as 19xx.
  if (date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return null;
  const precision: Intl.DateTimeFormatOptions =
    dayText !== undefined
      ? { dateStyle: "long" }
      : monthText !== undefined
        ? { year: "numeric", month: "long" }
        : { year: "numeric" };
  return formatDateTime(locale, date, precision);
}

/** Join names or other items the way the locale writes a list: "A, B and C", "A、B和C". */
export function formatList(items: string[], locale: Locale = getLocale()): string {
  return cached(listFormats, locale, () => new Intl.ListFormat(locale)).format(items);
}

/** Join items any one of which will do, the way the locale writes it: "A, B or C", "A、B或C". */
export function formatAlternatives(items: string[], locale: Locale = getLocale()): string {
  return cached(
    listFormats,
    `${locale}|or`,
    () => new Intl.ListFormat(locale, { type: "disjunction" }),
  ).format(items);
}

/** The pieces of `formatList`, so each item can render as its own element, such as a link. */
export function formatListParts(
  items: string[],
  locale: Locale = getLocale(),
): { type: "element" | "literal"; value: string }[] {
  return cached(listFormats, locale, () => new Intl.ListFormat(locale)).formatToParts(items);
}

/**
 * The pieces of a message, so the variables in `values` can render as their own elements, such
 * as links. `format` gets a marker to pass for each one; `name` is null for the text around them.
 */
export function formatMessageParts<Name extends string>(
  values: Record<Name, string>,
  format: (markers: Record<Name, string>) => string,
): { name: Name | null; value: string }[] {
  // Private-use characters, which no message contains and the pseudo-locale leaves alone.
  const first = 0xe0_00;
  const names = Object.keys(values) as Name[];
  const markers = Object.fromEntries(
    names.map((name, index) => [name, String.fromCodePoint(first + index)]),
  ) as Record<Name, string>;
  return format(markers)
    .split(/([\uE000-\uF8FF])/)
    .filter((text) => text !== "")
    .map((text) => {
      const name = names[(text.codePointAt(0) ?? 0) - first];
      return name === undefined ? { name: null, value: text } : { name, value: values[name] };
    });
}

/** Format a variable used as plain text: numbers get locale grouping, strings pass through. */
export function formatValue(locale: Locale, value: string | number): string {
  return typeof value === "number" ? formatNumber(locale, value) : value;
}

/**
 * Pick a select-expression variant the way Fluent does: an exact key match first, then the
 * number's plural category, then the default variant.
 */
export function select(
  locale: Locale,
  value: string | number,
  variants: Partial<Record<string, string>>,
  fallback: string,
  options: Intl.PluralRulesOptions = {},
): string {
  const exact = variants[String(value)];
  if (exact !== undefined) return exact;
  if (typeof value === "number") {
    const key = `${locale}|${JSON.stringify(options)}`;
    const category = cached(pluralRules, key, () => new Intl.PluralRules(locale, options)).select(
      value,
    );
    const plural = variants[category];
    if (plural !== undefined) return plural;
  }
  return variants[fallback] ?? "";
}

export { pseudoText } from "./pseudo";

/** IANA zones to choose from. Leaves out `Etc/GMT+1` and the like, whose signs are reversed. */
export function timeZoneNames(): string[] {
  return Intl.supportedValuesOf("timeZone").filter((zone) => !zone.startsWith("Etc/"));
}
