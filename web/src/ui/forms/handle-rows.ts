/** One row of `HandleFields` as typed. */
export type HandleRow = { platform: string; text: string; visibility: string };
export const blankHandle = (): HandleRow => ({ platform: "", text: "", visibility: "public" });
export const MAX_HANDLES = 10;
