import { parseInteger } from "@/navigation/query";
import { ApiError } from "@/api-client/api-error";

/** A submitted form's fields. A field a page's own form would always send fails as a 400. */
export class PostedForm {
  constructor(readonly data: FormData) {}

  static async read(request: Request): Promise<PostedForm> {
    return new PostedForm(await request.formData());
  }

  /** The trimmed value, or "" when the field is missing. */
  text(name: string): string {
    const value = this.data.get(name);
    return typeof value === "string" ? value.trim() : "";
  }

  /** The trimmed values of a field sent more than once, without blank ones. */
  texts(name: string): string[] {
    return this.data
      .getAll(name)
      .flatMap((value) => (typeof value === "string" && value.trim() !== "" ? [value.trim()] : []));
  }

  /** The trimmed value, or null when it is blank, which the API reads as "clear". */
  optional(name: string): string | null {
    const value = this.text(name);
    return value === "" ? null : value;
  }

  /** A text field that must be filled in. */
  required(name: string): string {
    const value = this.text(name);
    if (value === "") throw new ApiError(400);
    return value;
  }

  /** A required whole number. Indices and revisions can start at zero. */
  integer(name: string, minimum = 0): number {
    const value = parseInteger(this.text(name));
    if (value === undefined || value < minimum) throw new ApiError(400);
    return value;
  }

  id(name: string): number {
    return this.integer(name, 1);
  }

  ids(name: string): number[] {
    return this.data.getAll(name).map((field) => {
      const value = typeof field === "string" ? parseInteger(field.trim()) : undefined;
      if (value === undefined || value < 1) throw new ApiError(400);
      return value;
    });
  }

  /** Whether a checkbox without a value of its own was checked. */
  checked(name: string): boolean {
    return this.data.get(name) === "on";
  }
}
