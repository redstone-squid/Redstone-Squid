import * as m from "@/locales/messages.gen";
import { postForm, type FormAnswer } from "./post-form";

/**
 * Post a form to its action without leaving the page. Throws an `Error` whose message is ready
 * to show when the page refuses, the session expired or the connection fails.
 */
export async function postInPlace(form: HTMLFormElement): Promise<void> {
  let answer: FormAnswer;
  try {
    answer = await postForm(form);
  } catch {
    throw new Error(m.errorOffline());
  }
  if (answer.signedOut) throw new Error(m.errorSignedOut());
  if (answer.status >= 400) throw new Error(answer.message ?? m.errorGeneric());
}
