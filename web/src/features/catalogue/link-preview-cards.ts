import { mount, unmount } from "svelte";
import { unwrap } from "@/api-client/api-error";
import { BrowserApi } from "@/api-client/mutation";
import {
  accountCreatorStats,
  accountPublicGet,
  buildsSummaryGet,
  creatorNameSummary,
  recordsSummaryGet,
  tagsLookup,
} from "@/generated/sdk.gen";
import type {
  CreatorStats,
  PublicBuildSummary,
  PublicRecordSummary,
  TagDetail,
} from "@/generated/types.gen";
import LinkPreviewCard from "./LinkPreviewCard.svelte";
import type { LinkPreviewKind } from "./presentation";

export type LinkPreview =
  | { kind: "build"; build: PublicBuildSummary }
  | { kind: "record"; record: PublicRecordSummary }
  | { kind: "tag"; tag: TagDetail }
  | {
      kind: "creator";
      name: string;
      avatar: string | null;
      pronouns: string | null;
      bio: string | null;
      stats: CreatorStats;
    };

let api: BrowserApi | undefined;
// A page keeps each preview it loads, so hovering a link again shows it at once.
const loaded = new Map<string, Promise<LinkPreview | null>>();

async function load(
  client: BrowserApi["client"],
  kind: LinkPreviewKind,
  value: string,
): Promise<LinkPreview | null> {
  switch (kind) {
    case "build": {
      const build = unwrap(await buildsSummaryGet({ client, path: { build_id: Number(value) } }));
      return { kind, build };
    }
    case "record": {
      const [id, version] = value.split(":");
      const record = unwrap(
        await recordsSummaryGet({ client, path: { record_id: Number(id) }, query: { version } }),
      );
      return { kind, record };
    }
    case "tag": {
      return { kind, tag: unwrap(await tagsLookup({ client, query: { slug: value } })) };
    }
    case "creator": {
      const [profile, stats] = await Promise.all([
        accountPublicGet({ client, path: { account_id: value } }).then(unwrap),
        accountCreatorStats({ client, path: { account_id: value } }).then(unwrap),
      ]);
      if (profile.hidden) return null;
      // Most creators never set a display name; their page goes by their first credited name.
      const name = profile.display_name ?? profile.aliases?.[0]?.name;
      if (name == null) return null;
      return {
        kind,
        name,
        avatar: profile.avatar_url ?? null,
        pronouns: profile.pronouns ?? null,
        bio: profile.bio ?? null,
        stats,
      };
    }
    case "name": {
      const summary = unwrap(await creatorNameSummary({ client, query: { name: value } }));
      const { name, stats } = summary;
      return { kind: "creator", name, avatar: null, pronouns: null, bio: null, stats };
    }
  }
}

/** Load the preview for one link and mount its card in `panel` until `signal` aborts. */
export async function showLinkPreview(
  baseUrl: string,
  kind: LinkPreviewKind,
  value: string,
  panel: HTMLElement,
  signal: AbortSignal,
): Promise<boolean> {
  const key = `${kind}:${value}`;
  let pending = loaded.get(key);
  if (pending === undefined) {
    // A failure is forgotten, so a later hover tries again.
    api ??= new BrowserApi(baseUrl);
    pending = load(api.client, kind, value).catch(() => {
      loaded.delete(key);
      return null;
    });
    loaded.set(key, pending);
  }
  const preview = await pending;
  if (preview === null || signal.aborted) return false;
  const card = mount(LinkPreviewCard, { target: panel, props: { preview } });
  signal.addEventListener("abort", () => void unmount(card), { once: true });
  return true;
}
