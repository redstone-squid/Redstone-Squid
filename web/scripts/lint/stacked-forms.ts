import type { Rule } from "eslint";
import { type Attribute, isHiddenInput } from "./no-raw-elements.ts";

/** The parts of Svelte and Astro (JSX) nodes this rule reads. */
type MarkupNode = {
  type: string;
  kind?: string;
  value?: unknown;
  name?: { name?: unknown };
  startTag?: { attributes?: Attribute[] };
  openingElement?: { name?: { name?: unknown }; attributes?: Attribute[] };
  expression?: { type?: string };
  children?: MarkupNode[];
};
const attributeName = (attribute: Attribute) => attribute.key?.name ?? attribute.name?.name;

const isHiddenElement = (name: unknown, attributes: Attribute[]) =>
  name === "input" && isHiddenInput(attributes);

/** Whether a child of the form takes up space: not whitespace, a comment, or a hidden input. */
function isVisible(child: MarkupNode): boolean {
  switch (child.type) {
    case "JSXText":
    case "SvelteText": {
      return typeof child.value === "string" && child.value.trim() !== "";
    }
    case "SvelteHTMLComment": {
      return false;
    }
    case "JSXExpressionContainer": {
      return child.expression?.type !== "JSXEmptyExpression";
    }
    case "JSXElement": {
      return !isHiddenElement(
        child.openingElement?.name?.name,
        child.openingElement?.attributes ?? [],
      );
    }
    case "SvelteElement": {
      return !isHiddenElement(child.name?.name, child.startTag?.attributes ?? []);
    }
    default: {
      return true;
    }
  }
}

/**
 * Report a `<form>` that puts more than one visible child straight inside itself. A form is a
 * block with no gap, and src/ui components have no outer margins, so its field and button
 * would touch. Wrap them in `Layout pattern="stack"` and end with `FormActions`. A form with
 * its own `class` sets its spacing itself, which only layouts and features may do.
 */
export const stackedForms: Rule.RuleModule = {
  meta: {
    type: "problem",
    schema: [],
    messages: {
      unstacked:
        'A form has no gap between its children. Wrap them in Layout pattern="stack" and end with FormActions.',
    },
  },
  create(context) {
    function check(node: Rule.Node, attributes: Attribute[], children: MarkupNode[]): void {
      if (attributes.some((attribute) => attributeName(attribute) === "class")) return;
      if (children.filter(isVisible).length > 1) context.report({ node, messageId: "unstacked" });
    }
    return {
      SvelteElement(node: Rule.Node) {
        const element = node as MarkupNode;
        if (element.kind === "html" && element.name?.name === "form")
          check(node, element.startTag?.attributes ?? [], element.children ?? []);
      },
      JSXElement(node: Rule.Node) {
        const element = node as MarkupNode;
        if (element.openingElement?.name?.name === "form")
          check(node, element.openingElement.attributes ?? [], element.children ?? []);
      },
    };
  },
};
