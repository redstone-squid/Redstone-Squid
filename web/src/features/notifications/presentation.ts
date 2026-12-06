import { notificationsRoute, openNotificationRoute } from "@/navigation/notifications";
import type {
  InboxNotificationDetail,
  NotifiedBuildDetail,
  NotifiedRecordDetail,
} from "@/generated/types.gen";
import { formatList } from "@/locales/format";
import { localizePath } from "@/locales/locale";
import * as m from "@/locales/messages.gen";
import type { TimeText } from "@/ui/content/types";

const buildText = (build: NotifiedBuildDetail): string =>
  build.catalogue_name?.inline ?? m.submissionBuildNumber({ id: build.id });

// Records named before titles were stored carry only the label they had then.
const recordsText = (records: NotifiedRecordDetail[]): string =>
  formatList(
    records.flatMap((record) => record.catalogue_name?.inline ?? record.historical_label ?? []),
  );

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
      return { title: m.notificationsBuildDenied(), description: buildText(payload.build) };
    }
    case "creator_build_confirmed": {
      const author = payload.build.author_name;
      return {
        title:
          author == null || author === ""
            ? m.notificationsCreatorBuildUnnamed()
            : m.notificationsCreatorBuild({ author }),
        description: buildText(payload.build),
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
        description: m.notificationsRecordGainedDetail({
          records: recordsText(payload.records),
          build: buildText(payload.build),
        }),
      };
    }
    case "record_retired": {
      return {
        title: m.notificationsRecordRetired({ count: payload.records.length }),
        description: recordsText(payload.records),
      };
    }
  }
}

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
