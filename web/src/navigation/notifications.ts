import { integer, oneOf, text } from "@/navigation/query";
import { defineDynamicRoute, defineRoute } from "@/navigation/route";

/** The inbox: `unread=1` lists only unread notifications. */
export const notificationsRoute = defineRoute("/notifications", {
  unread: oneOf(["1"]),
  page: integer,
});
export const recentNotificationsRoute = defineRoute("/notifications/recent", { return: text });
export const openNotificationRoute = defineDynamicRoute("/notifications/:id", { to: text });
