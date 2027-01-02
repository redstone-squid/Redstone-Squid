import { render, screen, waitFor, within } from "@testing-library/svelte";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import NotificationList from "@/features/notifications/NotificationList.svelte";
import { notificationHref, notificationText } from "@/features/notifications/presentation";
import { UNREAD_EVENT } from "@/features/notifications/unread";
import type { InboxNotificationDetail } from "@/generated/types.gen";

const inbox = "https://test.invalid/notifications";
const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

function given<T>(value: T | undefined): T {
  if (value === undefined) throw new Error("The list is missing a row this test needs.");
  return value;
}

type Payload = InboxNotificationDetail["payload"];
const build = { id: 4, catalogue_name: null, status: "approved" as const, given_name: "Iris" };
const record = (id: number) => ({
  id,
  catalogue_name: null,
  historical_label: `Record ${id}`,
});
const entry = { event: null, author: "Sam", body: null, reasons: [] };
const row = (id: number, payload: Payload, read = false): InboxNotificationDetail => ({
  id,
  revision: 1,
  created_at: "2026-01-01T00:00:00Z",
  read_at: read ? "2026-01-02T00:00:00Z" : null,
  href: `/builds/${id}`,
  payload,
});
const suggestion = (approved: number): Payload => ({
  kind: "suggestion_resolved",
  name: "Sam",
  approved,
  total: 3,
});

it.each<[string, Payload, string, string | undefined]>([
  ["part of a suggestion", suggestion(2), "Your suggestion about Sam", "2 of 3 changes approved"],
  ["a refused suggestion", suggestion(0), "Your suggestion about Sam", "Rejected"],
  [
    "why a build was declined",
    { kind: "build_denied", build, entry: { ...entry, event: "rejected", body: "No video" } },
    "Your build was declined",
    "Iris: “No video”",
  ],
  [
    "a decision on an edit, not a message",
    { kind: "case_update", build, entry: { ...entry, event: "changes_requested" } },
    "Staff asked for changes",
    "Iris",
  ],
  [
    "staff who signed as staff, without a name",
    { kind: "case_update", build, entry: { ...entry, author: null } },
    "Staff wrote to you",
    "Iris",
  ],
  [
    "a submitter whose name is gone",
    { kind: "staff_case_reply", build, entry: { ...entry, author: null } },
    "The submitter replied",
    "Iris",
  ],
  [
    "a few of many records, and the build that holds them",
    { kind: "record_gained", build, records: [1, 2, 3, 4].map(record) },
    "New records",
    "Record 1, Record 2, Record 3, and others, held by Iris",
  ],
  [
    "an untitled draft",
    { kind: "draft_shared", draft_id: "d", draft_title: null },
    "You were invited to edit a draft",
    undefined,
  ],
])("names %s", (_, payload, title, description) => {
  expect(notificationText(row(1, payload))).toEqual({
    title,
    ...(description === undefined ? {} : { description }),
  });
});

it("marks an unread notification read on the way to what it is about", () => {
  expect(notificationHref(row(7, suggestion(1)))).toBe("/notifications/7?to=%2Fbuilds%2F7");
  expect(notificationHref(row(7, suggestion(1), true))).toBe("/builds/7");
});

it("applies row actions in place, and puts a row back when its dismissal fails", async () => {
  let refuse = true;
  const posted: unknown[] = [];
  server.use(
    http.post(inbox, async ({ request }) => {
      const form = await request.formData();
      posted.push([form.get("intent"), form.get("id")]);
      return refuse
        ? HttpResponse.json({ message: "Try later" }, { status: 503 })
        : new HttpResponse(null, { status: 204 });
    }),
  );
  let unread: number | undefined;
  const count = (event: Event) => (unread = (event as CustomEvent<{ count: number }>).detail.count);
  window.addEventListener(UNREAD_EVENT, count);
  const onemptied = vi.fn();
  render(NotificationList, {
    items: [row(1, suggestion(2)), row(2, suggestion(0), true)],
    label: "Inbox",
    empty: "Nothing here",
    unread: 5,
    action: inbox,
    returnTo: "/notifications",
    onemptied,
  });
  const rows = () => within(screen.getByRole("list", { name: "Inbox" })).getAllByRole("listitem");
  const button = (index: number, name: string) =>
    given(screen.getAllByRole("button", { name })[index]);
  const press = (index: number, name: string) => userEvent.click(button(index, name));

  await press(0, "Dismiss");
  expect(await screen.findByText("Try later")).toBeVisible();
  expect(rows()).toHaveLength(2);
  expect(unread).toBe(5);

  refuse = false;
  await press(0, "Mark as read");
  await waitFor(() => expect(unread).toBe(4));
  await press(0, "Dismiss");
  await waitFor(() => expect(rows()).toHaveLength(1));
  // Focus moves to the next row's button, not the top of the page.
  expect(button(0, "Dismiss")).toHaveFocus();
  expect(onemptied).not.toHaveBeenCalled();

  await press(0, "Dismiss");
  await waitFor(() => expect(onemptied).toHaveBeenCalledOnce());
  expect(posted.at(-1)).toEqual(["dismiss", "2"]);
  window.removeEventListener(UNREAD_EVENT, count);
});
