export type QueryValue = string | number | readonly string[];
type QueryField = (params: URLSearchParams, key: string) => QueryValue | undefined;
export type QueryFields = Record<string, QueryField>;
export type QueryState<Fields extends QueryFields> = {
  [Key in keyof Fields]: ReturnType<Fields[Key]>;
};
export type QueryPatch<State> = { [Key in keyof State]?: State[Key] | null };

/** Read the first value. The parser can normalize it or supply a fallback. */
export function scalar<Value extends string | number | undefined>(
  parse: (value: string | undefined) => Value,
) {
  return (params: URLSearchParams, key: string): Value => parse(params.get(key) ?? undefined);
}

export const text = scalar((value) => value);
export const trimmedText = scalar((value) => value?.trim() ?? "");

export function oneOf<const Value extends string>(choices: readonly Value[]) {
  return scalar((value) => choices.find((choice) => choice === value));
}

/** The hyphenated UUID used in account, collection, draft and submission addresses. */
export function parseUuid(value: string | undefined): string | undefined {
  return value !== undefined &&
    /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i.test(value)
    ? value.toLowerCase()
    : undefined;
}

/** A value as query strings spell it. */
export const lowercase = <Value extends string>(value: Value) =>
  value.toLowerCase() as Lowercase<Value>;

/** Undo `lowercase` for a value that is one of `choices`. */
export const fromLowercase = <Value extends string>(
  choices: readonly Value[],
  value: Lowercase<Value> | undefined,
): Value | undefined => choices.find((choice) => lowercase(choice) === value);

export function parseInteger(value: string | undefined): number | undefined {
  if (value === undefined || !/^-?\d+$/.test(value)) return undefined;
  const number = Number(value);
  return Number.isSafeInteger(number) ? number : undefined;
}

export const integer = scalar(parseInteger);

/** A number without a sign or exponent, such as 2.5. */
export const decimal = scalar((value) =>
  value !== undefined && /^\d{1,9}(?:\.\d{1,9})?$/.test(value) ? Number(value) : undefined,
);

/** Read repeated keys in URL order. Empty controls contribute no value. */
export function repeated(params: URLSearchParams, key: string): readonly string[] {
  return params.getAll(key).filter((value) => value !== "");
}

export function readQuery<Fields extends QueryFields>(
  fields: Fields,
  params: URLSearchParams,
): QueryState<Fields> {
  return Object.fromEntries(
    Object.entries(fields).map(([key, read]) => [key, read(params, key)]),
  ) as QueryState<Fields>;
}

export function patchQuery(
  params: URLSearchParams,
  patch: Record<string, QueryValue | null | undefined>,
): void {
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined) continue;
    if (value === null) params.delete(key);
    else if (typeof value === "object") {
      params.delete(key);
      for (const item of value) params.append(key, item);
    } else params.set(key, String(value));
  }
}
