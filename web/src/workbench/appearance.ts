import { homeRoute } from "@/navigation/site";
import { oneOf, scalar, text } from "@/navigation/query";
import { defineDynamicRoute, defineRoute, type NavigationContext } from "@/navigation/route";
import { parseContrast, parseTheme, type Contrast, type Theme } from "@/ui/themes";
import type { Group } from "./groups";

declare module "@/navigation/route" {
  // eslint-disable-next-line @typescript-eslint/consistent-type-definitions -- Context keys use interface merging.
  interface NavigationContext {
    appearance?: { theme: Theme; contrast: Contrast | null };
  }
}

const appearanceQuery = ({ appearance }: NavigationContext) => appearance ?? {};

type Request = { url: URL; locals: Pick<App.Locals, "theme" | "contrast"> };
export type SubmissionPreview = "draft-editor" | "review";

function appearance({ url, locals }: Request) {
  const { theme, contrast } = index.read(url);
  return { theme: theme ?? locals.theme ?? "light", contrast: contrast ?? null };
}

const fields = { theme: scalar(parseTheme), contrast: scalar(parseContrast) };
const index = defineRoute("/design-system", fields, appearanceQuery);
const trial = defineRoute(
  "/design-system-trial",
  { ...fields, scenario: oneOf(["retry", "upload-retry"]) },
  appearanceQuery,
);
const groupRoute = defineDynamicRoute(
  "/design-system/:group",
  { ...fields, q: text, scope: text, category: text, holders: text, where: text, node: text },
  appearanceQuery,
);
const group = (name: Group) => groupRoute({ group: name });
const previewRoute = defineDynamicRoute(
  "/design-system/submissions/:preview",
  { ...fields, scenario: text },
  appearanceQuery,
);
const submissionPreview = (preview: SubmissionPreview) => previewRoute({ preview });
const patterns = group("patterns");

export const workbench = {
  index,
  trial,
  group,
  submissionPreview,
  home: homeRoute,
  at(request: Request) {
    const retained = appearance(request);
    return {
      ...retained,
      effectiveContrast: retained.contrast ?? request.locals.contrast,
      nav: index.at(request.url, { appearance: retained }),
    };
  },
  trialAt(request: Request) {
    return trial.at(request.url, { appearance: appearance(request) });
  },
  patternForms(request: Request) {
    const nav = patterns.at(request.url, { appearance: appearance(request) });
    return {
      search: nav.form(["q"]),
      scopedSearch: nav.form(["q"], { scope: "builds" }),
      filter: nav.form(["category", "holders"]),
      scopedFilter: nav.form(["category", "holders"], { q: "door" }),
    };
  },
};
