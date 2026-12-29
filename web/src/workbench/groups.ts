import * as m from "@/locales/messages-workbench.gen";

/**
 * The workbench pages. The first area covers `src/ui`, a page per folder with the larger folders
 * split by use, and the second covers `src/features` by subject. Each page has a stories
 * component in `stories/`, imported by `src/pages/design-system/[group].astro`.
 */
export const AREAS = [
  {
    title: m.workbenchComponents,
    groups: {
      layout: m.storyLayout,
      content: m.storyContent,
      actions: m.storyActions,
      feedback: m.storyFeedback,
      data: m.storyData,
      navigation: m.storyNavigation,
      forms: m.storyForms,
      pickers: m.workbenchPickers,
      table: m.storyTable,
      chart: m.storyChart,
      overlays: m.storyOverlays,
      patterns: m.workbenchPageStructure,
      filtering: m.workbenchFiltering,
      tasks: m.workbenchTasks,
      motion: m.storyMotion,
    },
  },
  {
    title: m.workbenchFeatures,
    groups: {
      builds: m.navBuilds,
      buildpage: m.workbenchBuildPage,
      records: m.navRecords,
      history: m.workbenchRecordHistory,
      search: m.navSearch,
      tags: m.workbenchTagsAndCollections,
      submissions: m.storySubmissions,
      review: m.submissionReviewQueue,
      polls: m.pollsTitle,
      account: m.workbenchAccount,
      access: m.accessTitle,
    },
  },
] as const;

/** Every page's title by its slug. */
export const GROUPS = { ...AREAS[0].groups, ...AREAS[1].groups };
export type Group = keyof typeof GROUPS;

export function isGroup(value: string | undefined): value is Group {
  return value !== undefined && Object.hasOwn(GROUPS, value);
}
