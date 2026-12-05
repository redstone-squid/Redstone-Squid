import { Route } from "@/navigation/route";

/** The inbox: `unread=1` lists only unread notifications. */
export const notificationsRoute = new Route<{ unread: string; page: number }>("/notifications");
