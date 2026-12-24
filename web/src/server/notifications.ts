import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import {
  notificationInboxDismiss,
  notificationInboxList,
  notificationInboxMarkAllRead,
  notificationInboxMarkRead,
  notificationInboxMarkUnread,
  notificationPreferencesGet,
  notificationPreferencesUpdate,
} from "@/generated/sdk.gen";
import { notificationsRoute, openNotificationRoute } from "@/navigation/notifications";
import { load } from "./api";
import { cursorLinks } from "./pagination";
import { requireSession, returnPath, writeHeaders } from "./session";

/**
 * Loading for `/notifications`, the visitor's inbox, and the links that open a notification. Writes are POST forms to the inbox page; each redirects to the form's
 * `return` path, or back to the same inbox page. A form posted in place, with
 * `Accept: application/json`, gets 204 or the failure's message instead.
 */

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;

export async function loadInbox(context: Context) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const navigation = notificationsRoute.at(context.url);

  // A failed write renders the inbox again with the reason, under the API's status.
  let failure: { message: string; status: number } | null = null;
  if (context.request.method === "POST") {
    const form = await context.request.formData();
    const inPlace = context.request.headers.get("Accept") === "application/json";
    try {
      await write(context, form);
      if (inPlace) return new Response(null, { status: 204 });
      const back = form.get("return");
      return context.redirect(back === null ? navigation.update({}) : returnPath(back), 303);
    } catch (caught) {
      const error = ApiError.from(caught);
      if (error.status === 401 || error.status === 400) throw error;
      failure = { message: errorMessage(error), status: error.status };
      if (inPlace) return Response.json({ message: failure.message }, { status: error.status });
    }
  }

  const { unread: filter, cursor } = notificationsRoute.read(context.url);
  const unread = filter === "1";
  const [inbox, preferences] = await Promise.all([
    load(
      notificationInboxList({
        client,
        headers,
        // Numbered pages would skip items: dismissing or reading a row moves later ones up.
        query: { cursor, page_size: 20, unread_only: unread || undefined },
      }),
    ),
    load(notificationPreferencesGet({ client, headers })),
  ]);
  // A cursor whose page emptied as items were dismissed starts again from the newest.
  if (inbox.items.length === 0 && cursor !== undefined)
    return context.redirect(navigation.update({ cursor: null }), 303);
  return {
    items: inbox.items,
    unreadCount: inbox.unread_count,
    unread,
    inboxOff: !preferences.web_enabled,
    pagination: cursorLinks(context.url, inbox),
    filterHref: (only: boolean) => navigation.update({ unread: only ? "1" : null, cursor: null }),
    failure,
  };
}

async function write(context: Context, form: FormData): Promise<void> {
  const client = context.locals.api;
  const headers = writeHeaders(context);
  if (headers === undefined) throw new ApiError(401);
  const id = (name: string) => {
    const value = Number(form.get(name));
    if (!Number.isSafeInteger(value) || value <= 0) throw new ApiError(400);
    return value;
  };
  switch (form.get("intent")) {
    case "read": {
      await load(
        notificationInboxMarkRead({ client, headers, path: { notification_id: id("id") } }),
      );
      return;
    }
    case "unread": {
      await load(
        notificationInboxMarkUnread({ client, headers, path: { notification_id: id("id") } }),
      );
      return;
    }
    case "dismiss": {
      await load(
        notificationInboxDismiss({ client, headers, path: { notification_id: id("id") } }),
      );
      return;
    }
    case "read-all": {
      // Leave anything that arrived after the visitor's page loaded unread.
      const through = (form.get("through_id") ?? "") === "" ? undefined : id("through_id");
      await load(notificationInboxMarkAllRead({ client, headers, query: { through_id: through } }));
      return;
    }
    case "inbox-on": {
      await load(notificationPreferencesUpdate({ client, headers, body: { web_enabled: true } }));
      return;
    }
    default: {
      throw new ApiError(400);
    }
  }
}

/**
 * Mark one notification read and redirect to `to`, the path it leads to. A GET can mark it,
 * because opening it is what reading means; at worst another site marks one read. A failed
 * write still redirects, since the visitor came for the destination.
 */
export async function openNotification(context: Context, value: string | undefined) {
  requireSession(context);
  const destination = returnPath(openNotificationRoute.read(context.url).to);
  const id = Number(value);
  const headers = writeHeaders(context);
  if (Number.isSafeInteger(id) && id > 0 && headers !== undefined) {
    const result = await notificationInboxMarkRead({
      client: context.locals.api,
      headers,
      path: { notification_id: id },
    });
    if (result.error !== undefined)
      console.error(
        JSON.stringify({ event: "notification_read_failed", status: result.response?.status }),
      );
  }
  return context.redirect(destination, 303);
}
