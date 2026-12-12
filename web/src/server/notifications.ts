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
import { pageLinks, readPageAddress } from "./pagination";
import { requireSession, returnPath, writeHeaders } from "./session";

/**
 * Loading for `/notifications`, the visitor's inbox, the bell's panel, and the links that
 * open a notification. Writes are POST forms to the inbox page; each redirects to the form's
 * `return` path, or back to the same inbox page. A form posted in place, with
 * `Accept: application/json`, gets 204 or the failure's message instead.
 */

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;

/** How many notifications the bell's panel lists. */
const RECENT = 6;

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

  const unread = notificationsRoute.read(context.url).unread === "1";
  const address = readPageAddress(context.url.searchParams);
  const [inbox, preferences] = await Promise.all([
    load(
      notificationInboxList({
        client,
        headers,
        query: { ...address, unread_only: unread || undefined },
      }),
    ),
    load(notificationPreferencesGet({ client, headers })),
  ]);
  const { last, ...pagination } = pageLinks(context.url, address, inbox);
  // An old link, or an inbox that shrank as items expired, can ask for a page past the end.
  if (inbox.items.length === 0 && address.offset > 0) {
    if (last === null) return context.redirect(navigation.update({ page: null }), 303);
    return context.redirect(last.href, 303);
  }
  return {
    items: inbox.items,
    unreadCount: inbox.unread_count,
    unread,
    inboxOff: !preferences.web_enabled,
    pagination,
    filterHref: (only: boolean) => navigation.update({ unread: only ? "1" : null, page: null }),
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

/** The newest notifications and the unread count, for the bell's panel. */
export async function loadRecent(context: Context) {
  const inbox = await load(
    notificationInboxList({
      client: context.locals.api,
      headers: { Cookie: requireSession(context) },
      query: { offset: 0, page_size: RECENT },
    }),
  );
  return { items: inbox.items, unread: inbox.unread_count };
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
