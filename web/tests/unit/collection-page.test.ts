import { render, screen } from "@testing-library/svelte";
import { expect, it } from "vitest";
import CollectionPage from "@/features/catalogue/CollectionPage.svelte";
import type { CollectionDetail } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

const creator = { id: "red", display_name: "Red", avatar_url: null };
const collection: CollectionDetail = {
  id: "doors",
  title: "Door ideas",
  visibility: "public",
  revision: 3,
  owner: creator,
  description: "For later",
  updated_at: "2026-07-01T00:00:00Z",
  entry_count: 3,
  thumbnails: [],
  entry_id: null,
  owned: false,
  entries: [
    {
      id: "first",
      target: { kind: "creator", id: creator.id },
      card: creator,
      note: "Watch their next build",
    },
    {
      id: "second",
      target: { kind: "tag", id: 5 },
      card: {
        kind: "pattern",
        name: "Spiral",
        slug: "spiral",
        definition: "Rotating blocks\nMore detail",
      },
      note: null,
    },
    { id: "last", target: null, card: null, note: null },
  ],
};
const page = {
  collection,
  etag: null,
  owned: false,
  editing: false,
  confirmingDelete: false,
  failure: null,
  removed: null,
};

it("keeps notes and unavailable entries in order without offering visitors edits", () => {
  render(CollectionPage, page);
  const items = screen.getAllByRole("listitem");
  expect(items).toHaveLength(3);
  expect(items[0]).toHaveTextContent("Watch their next build");
  expect(screen.getByRole("link", { name: "Red" })).toHaveAttribute("href", "/creators/red");
  expect(items[1]).toHaveTextContent("Rotating blocks");
  expect(items[1]).not.toHaveTextContent("More detail");
  expect(items[2]).toHaveTextContent(m.collectionUnavailable());
  expect(screen.queryByRole("link", { name: m.collectionEdit() })).toBeNull();
});

it("limits moves at each end and keeps the original note editable", () => {
  render(CollectionPage, {
    ...page,
    collection: { ...collection, owned: true },
    owned: true,
    editing: true,
    etag: '"3"',
  });
  expect(screen.getByRole("button", { name: m.collectionMoveUp({ title: "Red" }) })).toBeDisabled();
  expect(screen.getByRole("button", { name: m.collectionMoveDown({ title: "Red" }) })).toHaveValue(
    "last",
  );
  expect(
    screen.getByRole("button", {
      name: m.collectionMoveDown({ title: m.collectionUnavailable() }),
    }),
  ).toBeDisabled();
  expect(screen.getAllByRole("textbox", { name: m.collectionNote() })[0]).toHaveValue(
    "Watch their next build",
  );
  expect(screen.getByRole("link", { name: m.collectionDone() })).toHaveAttribute(
    "href",
    "/collections/doors",
  );
});

it("lets the owner undo removal of the final item while showing the empty collection", () => {
  render(CollectionPage, {
    ...page,
    collection: {
      ...collection,
      owned: true,
      owner: null,
      visibility: "private",
      entries: [],
      entry_count: 0,
    },
    owned: true,
    editing: true,
    removed: { target: { kind: "tag", id: 5 }, note: null, title: "Spiral", before: null },
  });
  expect(screen.getByText(m.collectionEmpty())).toBeVisible();
  expect(screen.getByRole("button", { name: m.commonUndo() })).toBeVisible();
  expect(screen.getByRole("link", { name: m.favouritesBrowse() })).toBeVisible();
});
