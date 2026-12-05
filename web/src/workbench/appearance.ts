import { Route, type NavigationContext } from "@/navigation/route";
import { parseContrast, parseTheme, type Contrast, type Theme } from "@/ui/themes";
import type { Group } from "./groups";

type Appearance = { theme: Theme; contrast: Contrast };
declare module "@/navigation/route" {
  // eslint-disable-next-line @typescript-eslint/consistent-type-definitions -- Context keys use interface merging.
  interface NavigationContext {
    appearance?: { theme: Theme; contrast: Contrast | null };
  }
}

const appearanceQuery = ({ appearance }: NavigationContext) => appearance ?? {};

type Request = { url: URL; locals: Pick<App.Locals, "theme" | "contrast"> };
type PatternFields = { q: string; scope: string; category: string; holders: string };
export type SubmissionPreview = "draft-editor" | "review";
type PreviewFields = { scenario: string };
type TrialFields = { scenario: "retry" | "upload-retry" };

function appearance({ url, locals }: Request) {
  const theme = parseTheme(url.searchParams.get("theme")) ?? locals.theme ?? "light";
  const contrast = parseContrast(url.searchParams.get("contrast")) ?? null;
  return { theme, contrast };
}

const index = new Route<Appearance>("/design-system", appearanceQuery);
const trial = new Route<Appearance & TrialFields>("/design-system-trial", appearanceQuery);
const group = (name: Group) => new Route<Appearance>(`/design-system/${name}`, appearanceQuery);
const submissionPreview = (preview: SubmissionPreview) =>
  new Route<Appearance & PreviewFields>(`${group("submissions").path}/${preview}`, appearanceQuery);
const patterns = new Route<Appearance & PatternFields>(group("patterns").path, appearanceQuery);

export const workbench = {
  index,
  trial,
  group,
  submissionPreview,
  home: new Route<Record<string, never>>("/"),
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
