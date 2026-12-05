import type { APIRoute } from "astro";
import { openNotification } from "@/server/notifications";

/** Mark a notification read and follow it; see `notificationHref`. */
export const GET: APIRoute = (context) => openNotification(context, context.params.id);
