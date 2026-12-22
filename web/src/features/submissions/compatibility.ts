import { z } from "zod";

export const editions = ["Java", "Bedrock"] as const;
export type Edition = (typeof editions)[number];
const claimKinds = ["exact", "from", "between"] as const;
const claim = z.object({
  kind: z.enum(claimKinds),
  first: z.string(),
  last: z.string().nullable().optional(),
  exclude: z.boolean().optional(),
  onward: z.boolean().optional(),
});
const declaration = z.object({
  editions: z.array(z.object({ edition: z.enum(editions), claims: z.array(claim) })),
});
export type ReleaseClaim = z.infer<typeof claim>;
export type EditionClaims = z.infer<typeof declaration>["editions"][number];

export function readCompatibility(value: unknown): EditionClaims[] {
  return declaration.safeParse(value).data?.editions ?? [];
}
