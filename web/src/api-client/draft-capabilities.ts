/**
 * What this site's editor can render, sent when it creates a draft. The server refuses a
 * draft whose required fields need a capability the client lacks.
 */
export const WEB_CAPABILITIES = [
  "typed_credits",
  "repeatable_text",
  "showcase_tag_values",
  "link_list",
  "release_claims",
  "door_expansion",
  "movement_modes",
  "build",
];
