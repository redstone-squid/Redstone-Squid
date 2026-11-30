import { render, screen, within } from "@testing-library/svelte";
import { expect, it } from "vitest";
import CreatorProfile from "@/features/catalogue/CreatorProfile.svelte";
import * as m from "@/locales/messages.gen";

const url = new URL("https://squid.test/creators/123");
const profile = { id: "123", hidden: false };
const props = {
  url,
  profile,
  stats: {
    build_count: 0,
    builds_by_year: [],
    records_held: [],
    records_ever: 0,
    collaborators: [],
  },
  builds: { items: [], total: 0 },
  view: "cards" as const,
  pagination: {},
  signInHref: "/sign-in",
  moderation: null,
  nameFilter: null,
};

it("shows public profile details and links alternative credits to the filtered builds", () => {
  render(CreatorProfile, {
    ...props,
    nameFilter: "SB",
    profile: {
      ...profile,
      display_name: "Space Builder",
      aliases: [{ name: "Space Builder" }, { name: "SB" }],
      bio: "Redstone builder",
      pronouns: "they/them",
      joined_at: "2024-01-03T00:00:00Z",
      links: [{ url: "https://builder.example", label: "Build archive" }],
      identities: [
        { provider: "java", subject: "visible", display_name: "SpaceBuilder" },
        { provider: "discord", subject: "private" },
      ],
    },
  });
  const about = within(screen.getByRole("region", { name: m.creatorAbout() }));
  expect(about.getByText("Redstone builder")).toBeVisible();
  expect(about.getByRole("link", { name: /^Build archive/ })).toHaveAttribute(
    "rel",
    expect.stringContaining("nofollow"),
  );
  expect(about.getByText(/SpaceBuilder/)).toBeVisible();
  expect(about.queryByText("private")).toBeNull();
  expect(about.getByRole("link", { name: "SB" })).toHaveAttribute(
    "href",
    "/creators/123?name=SB#builds",
  );
  expect(about.queryByRole("link", { name: "Space Builder" })).toBeNull();
  expect(screen.getByText("they/them")).toBeVisible();
  expect(screen.getByText(m.creatorNameFilter({ name: "SB" }))).toBeVisible();
  expect(screen.getByRole("link", { name: m.creatorFollow() })).toHaveAttribute("href", "/sign-in");
});

it("uses the credited name when an account has no display name and lets a visitor follow", () => {
  render(CreatorProfile, {
    ...props,
    profile: {
      ...profile,
      aliases: [{ name: "SB" }],
      viewer: { is_self: false, subscription_id: null },
    },
    moderation: { etag: "profile-3", confirming: false },
  });
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("SB");
  expect(screen.getByRole("button", { name: m.creatorFollow() })).toHaveAttribute(
    "value",
    "follow",
  );
  expect(screen.getByRole("link", { name: m.creatorClear() })).toHaveAttribute(
    "href",
    "/creators/123?confirm=clear",
  );
  expect(screen.queryByRole("region", { name: m.creatorAbout() })).toBeNull();
});

it("posts the current subscription and requires the profile revision to confirm moderation", () => {
  render(CreatorProfile, {
    ...props,
    profile: { ...profile, viewer: { is_self: false, subscription_id: 17 } },
    moderation: { etag: "profile-3", confirming: true },
  });
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(m.creatorUnnamed());
  const unfollow = screen.getByRole("button", { name: m.creatorFollowing() });
  expect(unfollow).toHaveAttribute("aria-pressed", "true");
  expect(unfollow.closest("form")?.elements.namedItem("subscription")).toHaveValue("17");
  const clear = within(screen.getByRole("alert")).getByRole("button", { name: m.creatorClear() });
  expect(clear.closest("form")?.elements.namedItem("etag")).toHaveValue("profile-3");
});

it("keeps a hidden profile private while its owner can still edit it", () => {
  render(CreatorProfile, {
    ...props,
    profile: {
      ...profile,
      hidden: true,
      bio: "Private bio",
      viewer: { is_self: true, subscription_id: null },
    },
  });
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(m.creatorHidden());
  expect(screen.getByRole("link", { name: m.creatorEditProfile() })).toHaveAttribute(
    "href",
    "/settings/profile",
  );
  expect(screen.queryByText("Private bio")).toBeNull();
  expect(screen.queryByRole("region", { name: m.navBuilds() })).toBeNull();
});
