import { render, screen, within } from "@testing-library/svelte";
import { expect, it } from "vitest";
import { readBuildsState } from "@/features/catalogue/builds/builds-route";
import CreatorProfile from "@/features/catalogue/creators/CreatorProfile.svelte";
import * as m from "@/locales/messages.gen";

const url = new URL("https://squid.test/creators/123");
const profile = { id: "123", hidden: false, claimed: true, was_redirected: false };
const props = {
  url,
  profile,
  stats: {
    build_count: 0,
    builds_by_year: [],
    records: [],
    multi_size_records: [],
    record_holders: [],
    record_builds: 0,
    collaborators: [],
  },
  builds: { items: [], total: 0 },
  state: readBuildsState(new URLSearchParams()),
  view: "cards" as const,
  pagination: {},
  signInHref: "/sign-in",
};

it("shows public profile details and links other credited names to their pages", () => {
  render(CreatorProfile, {
    ...props,
    profile: {
      ...profile,
      name: "Space Builder",
      display_name: "Space Builder",
      aliases: [{ name: "Space Builder" }, { name: "SB" }],
      bio: "Redstone builder",
      pronouns: "they/them",
      joined_at: "2024-01-03T00:00:00Z",
      handles: [
        {
          platform: "website",
          value: "https://builder.example",
          url: "https://builder.example",
          label: "Build archive",
        },
        { platform: "java", value: "SpaceBuilder", verified: true },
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
  expect(about.getByRole("link", { name: "SB" })).toHaveAttribute("href", "/credits/SB");
  expect(about.queryByRole("link", { name: "Space Builder" })).toBeNull();
  expect(screen.getByText("they/them")).toBeVisible();
  expect(screen.getByRole("link", { name: m.creatorFollow() })).toHaveAttribute("href", "/sign-in");
});

it("lets a visitor follow a creator", () => {
  render(CreatorProfile, {
    ...props,
    profile: {
      ...profile,
      name: "SB",
      aliases: [{ name: "SB" }],
      viewer: { is_self: false, subscription_id: null },
    },
  });
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("SB");
  expect(screen.getByRole("button", { name: m.creatorFollow() })).toHaveAttribute(
    "value",
    "follow",
  );
  expect(screen.queryByRole("region", { name: m.creatorAbout() })).toBeNull();
});

it("posts the current subscription to unfollow", () => {
  render(CreatorProfile, {
    ...props,
    profile: { ...profile, viewer: { is_self: false, subscription_id: 17 } },
  });
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(m.creatorUnnamed());
  const unfollow = screen.getByRole("button", { name: m.creatorFollowing() });
  expect(unfollow).toHaveAttribute("aria-pressed", "true");
  expect(unfollow.closest("form")?.elements.namedItem("subscription")).toHaveValue("17");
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
