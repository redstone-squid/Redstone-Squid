/** A story's anchor on its page. */
export const storyId = (name: string): string => name.toLowerCase().replaceAll(" ", "-");
