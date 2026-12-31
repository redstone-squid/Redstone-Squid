import { existsSync, globSync, readFileSync, writeFileSync } from "node:fs";
import { DEFAULT_LOCALE, PUBLIC_LOCALES, SUPPORTED_LOCALES } from "../../src/locales/locale";
import { catalogContract, compareCatalogs } from "./catalogs";
import { compileCatalogs, functionName } from "./compile";
import { compileVocabulary, type Vocabulary } from "./vocabulary";

// Check the catalogs in src/locales/<locale>/messages.ftl, then compile them into
// src/locales/messages.gen.ts and the exported domain labels into src/locales/vocabulary.gen.ts.
function emit(path: string, source: string): void {
  if (process.argv.includes("--check")) return;
  if (!existsSync(path) || readFileSync(path, "utf8") !== source) writeFileSync(path, source);
}

// The source catalog comes first; pseudo-locales are compiled from it and have no catalog.
const catalogLocales = [DEFAULT_LOCALE, ...PUBLIC_LOCALES.filter((l) => l !== DEFAULT_LOCALE)];
const pseudoLocales = SUPPORTED_LOCALES.filter((locale) => !PUBLIC_LOCALES.includes(locale));
const catalogs: Record<string, string> = {};
for (const locale of catalogLocales) {
  const path = `src/locales/${locale}/messages.ftl`;
  catalogs[locale] =
    locale === DEFAULT_LOCALE || existsSync(path) ? readFileSync(path, "utf8") : "";
}
const english = catalogContract(catalogs[DEFAULT_LOCALE] ?? "");
for (const locale of catalogLocales.slice(1)) {
  compareCatalogs(english, catalogContract(catalogs[locale] ?? ""), locale);
}

// Catalog imports use the namespace m, so each call names its message statically.
// The bundler shares modules between hydrated islands. Emit story-only functions in
// their own modules and keep staff workspace messages separate so public pages do not
// download the entire workbench catalog.
const WORKBENCH = "workbench";
const usedByModule = new Map<string, Set<string>>();
const owners = new Map<string, string>();
for (const file of globSync("src/**/*.{ts,svelte,astro}")) {
  if (file.endsWith(".gen.ts")) continue;
  const story = /\/workbench\/stories\/(\w+)Stories\.svelte$/.exec(file)?.[1]?.toLowerCase() ?? "";
  const source = readFileSync(file, "utf8");
  const user = source.includes("@/locales/messages-workspace.gen")
    ? "workspace"
    : story !== ""
      ? story
      : /\/(?:workbench|design-system)[/.]/.test(file)
        ? WORKBENCH
        : "";
  for (const match of source.matchAll(/\bm\.([A-Za-z0-9]+)/g)) {
    const name = match[1];
    if (name === undefined) continue;
    if (user !== "") {
      const uses = usedByModule.get(user) ?? new Set<string>();
      uses.add(name);
      usedByModule.set(user, uses);
    }
    const owner = owners.get(name);
    const inWorkbench =
      owner !== "" && user !== "" && owner !== "workspace" && user !== "workspace";
    owners.set(name, owner === undefined || owner === user ? user : inWorkbench ? WORKBENCH : "");
  }
}
const unused = Object.keys(english).filter((id) => !owners.has(functionName(id)));
if (unused.length > 0)
  throw new Error(`Delete these messages or use them in src/:\n${unused.join("\n")}`);

function messageModule(name: string): string {
  const owner = owners.get(name);
  return owner !== undefined && owner !== "" ? `messages-${owner}.gen` : "messages.gen";
}
/** Re-exports `names`, for a module whose importers expect them alongside its own messages. */
function reexport(names: string[], owner: string): string[] {
  const module = owner === "" ? "messages.gen" : `messages-${owner}.gen`;
  return names.length > 0 ? [`export { ${names.toSorted().join(", ")} } from "./${module}";`] : [];
}
const ownedBy = (owner: string) => (name: string) => owners.get(name) === owner;
const compile = (owner: string) =>
  compileCatalogs(catalogs, pseudoLocales, ownedBy(owner), messageModule);

emit("src/locales/messages.gen.ts", compile(""));
for (const [owner, uses] of usedByModule) {
  const others = ["", WORKBENCH].filter((other) => other !== owner);
  emit(
    `src/locales/messages-${owner}.gen.ts`,
    [
      compile(owner),
      ...others.flatMap((other) => reexport([...uses].filter(ownedBy(other)), other)),
    ].join("\n"),
  );
}
const vocabulary = JSON.parse(readFileSync("../contracts/vocabulary.json", "utf8")) as Vocabulary;
emit("src/locales/vocabulary.gen.ts", compileVocabulary(vocabulary, catalogLocales, pseudoLocales));
console.info(
  `Compiled ${Object.keys(english).length} messages in ${SUPPORTED_LOCALES.length} locales.`,
);
