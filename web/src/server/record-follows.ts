import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import {
  notificationSubscriptionCreate,
  notificationSubscriptionDelete,
} from "@/generated/sdk.gen";
import type { RecordViewer } from "@/generated/types.gen";
import { load } from "./api";
import type { PostedForm } from "./posted-form";
import { requireWriteSession, signInHref } from "./session";

/** The follow button of record pages, which post its form to themselves in a `follow` field. */

type Context = Pick<APIContext, "cookies" | "locals">;

/** Preserve aliases even when they point to the selected release today. */
export const recordFollowScope = (scope: string, versionId?: number | null): string | undefined =>
  scope.includes(".") ? (versionId == null ? undefined : String(versionId)) : scope;

export const recordFollow = (
  context: Context,
  viewer: RecordViewer | null | undefined,
): { signInHref: string } | { subscription: number | null } =>
  viewer == null
    ? { signInHref: signInHref(context.locals.requestedPath) }
    : { subscription: viewer.subscription_id };

/** Follow or stop following as a form asked, or throw 400 for any other form. */
export async function writeRecordFollow(
  context: Context,
  form: PostedForm,
  { scope, recordId }: { scope: string | undefined; recordId: () => Promise<number> },
): Promise<void> {
  const client = context.locals.api;
  const headers = requireWriteSession(context);
  const action = form.text("follow");
  if (action === "add" && scope !== undefined) {
    await load(
      notificationSubscriptionCreate({
        client,
        headers,
        body: { kind: "record", record_id: await recordId(), record_scope: scope },
      }),
    );
  } else if (action === "remove") {
    await load(
      notificationSubscriptionDelete({
        client,
        headers,
        path: { subscription_id: form.id("subscription") },
      }),
    );
  } else throw new ApiError(400);
}
