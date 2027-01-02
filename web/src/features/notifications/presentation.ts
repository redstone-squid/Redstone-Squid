import Archive from "@lucide/svelte/icons/archive";
import CircleCheck from "@lucide/svelte/icons/circle-check";
import CircleX from "@lucide/svelte/icons/circle-x";
import ClipboardList from "@lucide/svelte/icons/clipboard-list";
import FilePen from "@lucide/svelte/icons/file-pen";
import MessageSquare from "@lucide/svelte/icons/message-square";
import MessageSquareReply from "@lucide/svelte/icons/message-square-reply";
import Search from "@lucide/svelte/icons/search";
import Trophy from "@lucide/svelte/icons/trophy";
import UserRound from "@lucide/svelte/icons/user-round";
import type { LucideIcon } from "@lucide/svelte";
import { notificationsRoute, openNotificationRoute } from "@/navigation/notifications";
import type {
  CaseNotification,
  InboxNotificationDetail,
  NotifiedBuildDetail,
  NotifiedRecordDetail,
} from "@/generated/types.gen";
import { versionScopeLabel } from "@/locales/vocabulary.gen";
import { formatList } from "@/locales/format";
import { localizePath } from "@/locales/locale";
import * as m from "@/locales/messages.gen";
import { catalogueReference } from "@/locales/openings";
import type { TimeText } from "@/ui/content/types";
import { UNREAD_EVENT, type UnreadChange } from "./unread";

const buildText = (build: NotifiedBuildDetail): string =>
  build.given_name ??
  (build.catalogue_name == null
    ? m.submissionBuildNumber({ id: build.id })
    : catalogueReference(build.catalogue_name));

const RECORDS_SHOWN = 3;

// Records named before titles were stored carry only the label they had then.
const recordsText = (records: NotifiedRecordDetail[]): string =>
  formatList([
    ...records
      .slice(0, RECORDS_SHOWN)
      .flatMap((record) => record.catalogue_name?.inline ?? record.historical_label ?? []),
    ...(records.length > RECORDS_SHOWN ? [m.notificationsRecordsOthers()] : []),
  ]);

// The holder is named only when its creator named it, since otherwise it repeats the record.
const gainedText = (build: NotifiedBuildDetail, records: NotifiedRecordDetail[]): string =>
  build.given_name === null
    ? recordsText(records)
    : m.notificationsRecordHeldBy({ record: recordsText(records), build: build.given_name });

const caseTitle = ({ kind, entry }: CaseNotification): string => {
  if (entry.event === "changes_requested") return m.notificationsCaseChanges();
  if (entry.event === "approved") return m.notificationsCaseEditApproved();
  if (entry.event === "rejected") return m.notificationsCaseEditRejected();
  if (kind === "staff_case_reply") {
    return entry.author === null
      ? m.notificationsCaseReplySubmitter()
      : m.notificationsCaseReply({ author: entry.author });
  }
  return entry.author === null
    ? m.notificationsCaseMessageStaff()
    : m.notificationsCaseMessage({ author: entry.author });
};

// Long messages are cut here; the submission page shows them whole.
const EXCERPT = 140;

const caseDetail = (build: NotifiedBuildDetail, body: string | null | undefined): string =>
  body === null || body === undefined || body === ""
    ? buildText(build)
    : m.notificationsCaseDetail({
        build: buildText(build),
        message: body.length > EXCERPT ? `${body.slice(0, EXCERPT - 1)}…` : body,
      });

/** What a notification says: a headline, and the build or records it is about. */
export function notificationText({ payload }: InboxNotificationDetail): {
  title: string;
  description?: string;
} {
  switch (payload.kind) {
    case "build_confirmed": {
      return { title: m.notificationsBuildConfirmed(), description: buildText(payload.build) };
    }
    case "build_denied": {
      return {
        title: m.notificationsBuildDenied(),
        description: caseDetail(payload.build, payload.entry?.body),
      };
    }
    case "search_match": {
      return { title: m.notificationsSearchMatch(), description: buildText(payload.build) };
    }
    case "creator_build_confirmed": {
      // The notification names the build, not who posted it.
      return {
        title: m.notificationsCreatorBuildUnnamed(),
        description: buildText(payload.build),
      };
    }
    case "suggestion_resolved": {
      return {
        title: m.notificationsPerson({ name: payload.name }),
        description:
          payload.approved === 0
            ? m.creatorClaimRejected()
            : m.personApprovedSome({ approved: payload.approved, count: payload.total }),
      };
    }
    case "draft_shared": {
      return {
        title:
          payload.draft_title === null
            ? m.notificationsDraftSharedUntitled()
            : m.notificationsDraftShared({ draft: payload.draft_title }),
      };
    }
    case "staff_build_submitted": {
      return { title: m.notificationsStaffSubmission(), description: buildText(payload.build) };
    }
    case "record_gained": {
      return {
        title: m.notificationsRecordGained({ count: payload.records.length }),
        description: gainedText(payload.build, payload.records),
      };
    }
    case "record_alias_changed": {
      const { alias, previous, current } = payload.transition;
      return {
        title: m.notificationsRecordTransition({
          alias: alias === "up_to_date" ? versionScopeLabel(alias) : alias,
          previous,
          current,
          count: payload.records.length,
        }),
        description: recordsText(payload.records),
      };
    }
    case "record_retired": {
      return {
        title: m.notificationsRecordRetired({ count: payload.records.length }),
        description: recordsText(payload.records),
      };
    }
    case "case_update":
    case "staff_case_reply": {
      return {
        title: caseTitle(payload),
        description: caseDetail(payload.build, payload.entry.body),
      };
    }
  }
}

type Kind = InboxNotificationDetail["payload"]["kind"];

const looks = {
  build_confirmed: { icon: CircleCheck, tone: "bg-success-soft text-success" },
  build_denied: { icon: CircleX, tone: "bg-danger-soft text-danger" },
  search_match: { icon: Search, tone: "bg-accent-soft text-accent" },
  creator_build_confirmed: { icon: UserRound, tone: "bg-accent-soft text-accent" },
  suggestion_resolved: { icon: UserRound, tone: "bg-surface-muted text-fg-muted" },
  draft_shared: { icon: FilePen, tone: "bg-surface-muted text-fg-muted" },
  staff_build_submitted: { icon: ClipboardList, tone: "bg-warning-soft text-warning" },
  record_gained: { icon: Trophy, tone: "bg-accent-soft text-accent" },
  record_alias_changed: { icon: Trophy, tone: "bg-accent-soft text-accent" },
  record_retired: { icon: Archive, tone: "bg-surface-muted text-fg-muted" },
  case_update: { icon: MessageSquare, tone: "bg-accent-soft text-accent" },
  staff_case_reply: { icon: MessageSquareReply, tone: "bg-warning-soft text-warning" },
} satisfies Record<Kind, { icon: LucideIcon; tone: string }>;

/** The icon that says at a glance what kind of news a notification is, and its colors. */
export const notificationLook = ({ payload }: InboxNotificationDetail) => looks[payload.kind];

export const notificationTime = ({ created_at: date }: InboxNotificationDetail): TimeText => ({
  datetime: date,
  label: m.notificationsReceived({ date }),
  title: m.notificationsReceivedExact({ date }),
});

/**
 * Where a notification leads: what it is about, or the inbox when it names nothing. An unread
 * one goes through `/notifications/{id}`, which marks it read first. Speculation rules skip
 * those links, so hovering one never marks it read.
 */
export function notificationHref({ id, href, read_at }: InboxNotificationDetail): string {
  const target = localizePath(href ?? notificationsRoute.path);
  return read_at === null ? openNotificationRoute({ id }).href({ query: { to: target } }) : target;
}

/** The bell's badge, which stops counting at 99. */
export const unreadBadge = (count: number): string | undefined =>
  count === 0
    ? undefined
    : count > 99
      ? m.notificationsBadgeMore({ count: 99 })
      : m.notificationsBadge({ count });

/** Tell the bell the inbox now has `count` unread notifications. */
export function reportUnread(count: number): void {
  const detail = {
    count,
    name: m.notificationsBell({ count }),
    badge: unreadBadge(count) ?? "",
  } satisfies UnreadChange;
  window.dispatchEvent(new CustomEvent(UNREAD_EVENT, { detail }));
}
