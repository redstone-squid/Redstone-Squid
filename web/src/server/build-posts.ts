import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import { buildsDecideVersionResults, buildsReportCompatibility } from "@/generated/sdk.gen";
import { buildRoute } from "@/navigation/builds";
import { load } from "./api";
import { writeFavourite } from "./favourites";
import { PostedForm } from "./posted-form";
import { requireWriteSession } from "./session";

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;
/** Why a version form failed, and the version a member's result was for, to fill in again. */
type VersionFailure = { message: string; status: number; version?: string };

/**
 * Carry out what a form on a build's page posts: the favourite toggle, a member's version
 * result, or a staff decision on the waiting ones. Returns a redirect back to the page, where
 * `done` names the notice, or why a version form failed, for the page to show.
 */
export async function answerBuildPost(
  context: Context,
  id: number,
): Promise<Response | VersionFailure> {
  const route = buildRoute({ id });
  const form = await PostedForm.read(context.request);
  if (form.data.has("favourite")) {
    await writeFavourite(context, form);
    return context.redirect(route.href(), 303);
  }
  const options = {
    client: context.locals.api,
    headers: requireWriteSession(context),
    path: { build_id: id },
  };
  const version = form.text("version");
  const deciding = form.text("intent") === "decide";
  try {
    if (deciding) {
      const outcome = form.text("outcome");
      const compatible = outcome === "works" ? true : outcome === "fails" ? false : null;
      await load(buildsDecideVersionResults({ ...options, body: { version, compatible } }));
      return context.redirect(
        route.href({ query: { done: "decided", decided_version: version }, fragment: "versions" }),
        303,
      );
    }
    const works = form.text("works");
    if (works !== "works" && works !== "fails") return new Response(null, { status: 400 });
    const result = await load(
      buildsReportCompatibility({ ...options, body: { version, compatible: works === "works" } }),
    );
    return context.redirect(
      route.href({ query: { done: result.counted ? "added" : "pending" }, fragment: "versions" }),
      303,
    );
  } catch (caught) {
    const error = ApiError.from(caught);
    if (error.status === 401) throw error;
    return {
      message: errorMessage(error),
      status: error.status,
      version: deciding || version === "" ? undefined : version,
    };
  }
}
