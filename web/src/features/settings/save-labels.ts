import * as m from "@/locales/messages.gen";
import type { SaveState } from "@/ui/feedback/save-state";

/** What `SaveStatus` says beside a setting that saves itself. */
export const saveLabels = (): Record<SaveState, string> => ({
  idle: "",
  dirty: "",
  saving: m.commonSaving(),
  saved: m.settingsSaved(),
  offline: m.errorOffline(),
  error: m.errorGeneric(),
  conflict: m.errorConflict(),
});
