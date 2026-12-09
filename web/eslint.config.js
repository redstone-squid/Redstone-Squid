import eslint from "@eslint/js";
import vitest from "@vitest/eslint-plugin";
import astro from "eslint-plugin-astro";
import betterTailwind from "eslint-plugin-better-tailwindcss";
import playwright from "eslint-plugin-playwright";
import regexp from "eslint-plugin-regexp";
import sonarjs from "eslint-plugin-sonarjs";
import svelte from "eslint-plugin-svelte";
import unicorn from "eslint-plugin-unicorn";
import globals from "globals";
import tseslint from "typescript-eslint";
import { arbitraryValue, uiArbitraryValue } from "./scripts/lint/arbitrary-values.ts";
import { importBoundaries } from "./scripts/lint/import-boundaries.ts";
import { noRawElements } from "./scripts/lint/no-raw-elements.ts";
import { noRawText } from "./scripts/lint/no-raw-text.ts";
import { stackedForms } from "./scripts/lint/stacked-forms.ts";

const arbitraryColor = {
  pattern:
    "^(?:.*:)?(?:bg|text|border|outline|ring|fill|stroke|accent|caret|decoration|shadow|from|via|to)-\\[(?:#|rgb|hsl|oklch|color)",
  message: "Use a theme color from src/ui/themes.css instead of an arbitrary color.",
};

const rawDuration = {
  pattern: "^(?:.*:)?(?:duration|delay)-\\d",
  message: "Use a duration token: duration-fast, duration-normal, or duration-slow.",
};
const viewportBreakpoint = {
  pattern: "^(?:.*:)?(?:max-)?(?:sm|md|lg|xl|2xl|min-\\[.*\\]|max-\\[.*\\]):",
  message:
    "Use a container query (@container with @md: and similar) or a fluid layout instead of a viewport breakpoint.",
};
// Screens get their spacing from ui components (Layout's gap, Section, Card's padding), so the
// rhythm between and inside page parts stays the same on every screen.
const rawSpacing = {
  pattern: String.raw`^(?:.*:)?-?(?:gap(?:-[xy])?|space-[xy]|[mp][xytrblse]?)-(?:\d|px)`,
  message:
    "Screens take spacing from src/ui: use Layout's gap, Section, or a component's padding instead of gap, margin, or padding utilities.",
};
// The restrictions also read every string value in object literals assigned to a variable,
// such as `const widths = { lg: "min-w-72" }`, which the default selectors skip. Only this
// rule reads them: labels in such objects are not classes, so unknown-class checks would
// misfire, while a label rarely looks like a restricted class.
const restrictClasses = (...restrict) => ({
  "better-tailwindcss/no-restricted-classes": [
    "error",
    {
      restrict: [arbitraryColor, rawDuration, ...restrict],
      selectors: { extends: [{ kind: "variable", name: ".*", match: [{ type: "objectValues" }] }] },
    },
  ],
});

// Shared so blocks that add restrictions keep these.
const restrictedSyntax = [
  {
    selector: "TSAsExpression > TSAsExpression",
    message: "A double assertion hides a type error. Fix the types or decode the value.",
  },
  {
    selector: "AssignmentExpression[left.property.name=/^(innerHTML|outerHTML)$/]",
    message: "Render markup through Svelte or Astro so it is escaped.",
  },
  {
    selector:
      "ImportDeclaration[source.value=/locales\\/messages\\.gen$/] > :matches(ImportSpecifier, ImportDefaultSpecifier, ImportNamespaceSpecifier[local.name!='m'])",
    message: 'Import messages as `import * as m from "@/locales/messages.gen"`.',
  },
];

const typedFiles = ["**/*.ts", "**/*.svelte"];
// The typed presets also set the TypeScript parser, which would replace Svelte's parser,
// so Svelte files take only their rules.
const typedRules = Object.assign(
  {},
  ...[...tseslint.configs.strictTypeChecked, ...tseslint.configs.stylisticTypeChecked].map(
    (config) => config.rules ?? {},
  ),
);

export default tseslint.config(
  {
    ignores: [
      ".bun-cache/**",
      ".bun-tmp/**",
      ".astro/**",
      ".playwright-browsers/**",
      "dist/**",
      "eslint.config.js",
      "coverage/**",
      "src/generated/**",
      "**/*.gen.ts",
      "playwright-report/**",
      "test-results/**",
      "review-gallery/**",
    ],
  },
  eslint.configs.recommended,
  {
    rules: {
      eqeqeq: ["error", "smart"],
      "no-console": ["error", { allow: ["info", "warn", "error"] }],
      "no-param-reassign": "error",
      "object-shorthand": "error",
      "prefer-template": "error",
      "no-restricted-syntax": ["error", ...restrictedSyntax],
    },
  },
  // Chosen rules, not the presets: unicorn's modern-API rules and SonarJS's bug patterns.
  // The presets mostly restate typescript-eslint or fight local conventions such as null
  // from the API and PascalCase component files.
  {
    files: ["**/*.{js,ts,svelte,astro}"],
    plugins: { regexp, sonarjs, unicorn },
    rules: {
      ...regexp.configs["flat/recommended"].rules,
      "unicorn/error-message": "error",
      "unicorn/new-for-builtins": "error",
      "unicorn/no-array-push-push": "error",
      "unicorn/no-array-sort": "error",
      "unicorn/no-instanceof-builtins": "error",
      "unicorn/no-lonely-if": "error",
      "unicorn/no-new-array": "error",
      "unicorn/no-typeof-undefined": "error",
      "unicorn/no-useless-fallback-in-spread": "error",
      "unicorn/no-useless-spread": "error",
      "unicorn/prefer-array-find": "error",
      "unicorn/prefer-array-flat-map": "error",
      "unicorn/prefer-array-some": "error",
      "unicorn/prefer-at": "error",
      "unicorn/prefer-date-now": "error",
      "unicorn/prefer-dom-node-text-content": "error",
      "unicorn/prefer-includes": "error",
      "unicorn/prefer-iterator-to-array": "error",
      "unicorn/prefer-keyboard-event-key": "error",
      "unicorn/prefer-logical-operator-over-ternary": "error",
      "unicorn/prefer-modern-dom-apis": "error",
      "unicorn/prefer-negative-index": "error",
      "unicorn/prefer-node-protocol": "error",
      "unicorn/prefer-number-properties": "error",
      "unicorn/prefer-optional-catch-binding": "error",
      "unicorn/prefer-regexp-test": "error",
      "unicorn/prefer-response-static-json": "error",
      "unicorn/prefer-set-has": "error",
      "unicorn/prefer-string-replace-all": "error",
      "unicorn/prefer-string-slice": "error",
      "unicorn/prefer-string-starts-ends-with": "error",
      "unicorn/prefer-structured-clone": "error",
      "unicorn/prefer-type-error": "error",
      "unicorn/prefer-url-href": "error",
      "unicorn/switch-case-braces": "error",
      "unicorn/text-encoding-identifier-case": "error",
      "unicorn/throw-new-error": "error",
      "sonarjs/no-all-duplicated-branches": "error",
      "sonarjs/no-collapsible-if": "error",
      "sonarjs/no-collection-size-mischeck": "error",
      "sonarjs/no-duplicated-branches": "error",
      "sonarjs/no-element-overwrite": "error",
      "sonarjs/no-empty-collection": "error",
      "sonarjs/no-gratuitous-expressions": "error",
      "sonarjs/no-identical-conditions": "error",
      "sonarjs/no-identical-expressions": "error",
      "sonarjs/no-identical-functions": "error",
      "sonarjs/no-ignored-return": "error",
      "sonarjs/no-inverted-boolean-check": "error",
      "sonarjs/no-misleading-array-reverse": "error",
      "sonarjs/no-redundant-boolean": "error",
      "sonarjs/no-redundant-jump": "error",
      "sonarjs/no-same-line-conditional": "error",
      "sonarjs/no-unused-collection": "error",
      "sonarjs/no-useless-catch": "error",
      "sonarjs/non-existent-operator": "error",
      "sonarjs/prefer-single-boolean-return": "error",
    },
  },
  ...tseslint.configs.strictTypeChecked.map((config) => ({ ...config, files: ["**/*.ts"] })),
  ...tseslint.configs.stylisticTypeChecked.map((config) => ({ ...config, files: ["**/*.ts"] })),
  ...svelte.configs.recommended,
  // The Svelte preset parses rune modules with its own parser; hand their TypeScript back.
  {
    files: ["**/*.svelte.ts"],
    languageOptions: { parserOptions: { parser: tseslint.parser } },
  },
  {
    files: ["**/*.svelte"],
    languageOptions: {
      globals: globals.browser,
      parserOptions: { parser: tseslint.parser },
    },
    plugins: { "@typescript-eslint": tseslint.plugin },
    rules: {
      ...typedRules,
      // Linting cannot resolve the prop types of imported components, so values they pass
      // back look like `any`. svelte-check type-checks these files instead.
      "@typescript-eslint/no-unsafe-argument": "off",
      "@typescript-eslint/no-unsafe-assignment": "off",
      "@typescript-eslint/no-unsafe-call": "off",
      "@typescript-eslint/no-unsafe-member-access": "off",
      "@typescript-eslint/no-unsafe-return": "off",
      // `let { ... } = $props()` must use let; svelte/prefer-const understands runes.
      "prefer-const": "off",
      "no-unused-vars": "off",
      "svelte/block-lang": ["error", { script: "ts" }],
      "svelte/button-has-type": "error",
      "svelte/no-inline-styles": "error",
      "svelte/no-target-blank": "error",
      "svelte/prefer-const": "error",
    },
  },
  {
    files: typedFiles,
    languageOptions: {
      // Changing extensions between files makes the TypeScript service reload the project.
      parserOptions: {
        projectService: true,
        tsconfigRootDir: import.meta.dirname,
        extraFileExtensions: [".svelte"],
      },
    },
    rules: {
      "@typescript-eslint/consistent-type-definitions": ["error", "type"],
      "@typescript-eslint/consistent-type-imports": ["error", { fixStyle: "inline-type-imports" }],
      "@typescript-eslint/no-confusing-void-expression": "off",
      "@typescript-eslint/no-import-type-side-effects": "error",
      "@typescript-eslint/prefer-readonly": "error",
      "@typescript-eslint/require-array-sort-compare": ["error", { ignoreStringArrays: true }],
      "@typescript-eslint/restrict-template-expressions": [
        "error",
        { allowNumber: true, allowBoolean: true, allowNullish: false },
      ],
      "@typescript-eslint/strict-boolean-expressions": [
        "error",
        { allowString: false, allowNumber: false, allowNullableBoolean: true },
      ],
      "@typescript-eslint/switch-exhaustiveness-check": [
        "error",
        { considerDefaultExhaustiveForUnions: true },
      ],
    },
  },
  {
    files: ["**/*.ts"],
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
  },
  ...tseslint.configs.recommended.map((config) => ({ ...config, files: ["**/*.astro"] })),
  ...astro.configs.recommended,
  ...astro.configs["jsx-a11y-recommended"],
  {
    ...tseslint.configs.disableTypeChecked,
    files: ["**/*.astro", "**/*.astro/*.{js,ts}"],
  },
  {
    files: ["**/*.astro"],
    rules: {
      "astro/no-exports-from-components": "error",
      "astro/no-set-html-directive": "error",
      "astro/no-unsafe-inline-scripts": [
        "error",
        // Speculation rules are JSON the browser reads, not script it runs.
        { allowNonExecutingTypes: ["application/ld+json", "speculationrules"] },
      ],
    },
  },
  {
    // Class names must exist in the theme, and colors come from tokens rather than arbitrary
    // values. Prettier sorts classes, so ordering and wrapping rules stay off.
    files: ["src/**/*.{ts,astro,svelte}"],
    // No markup: their object values are data, such as the pseudo-locale's "[Ƥšéûđö]" label.
    ignores: ["src/locales/**", "src/server/**"],
    plugins: { "better-tailwindcss": betterTailwind },
    settings: {
      "better-tailwindcss": {
        entryPoint: "src/ui/app.css",
      },
    },
    rules: {
      "better-tailwindcss/no-unknown-classes": "error",
      "better-tailwindcss/no-conflicting-classes": "error",
      "better-tailwindcss/no-duplicate-classes": "error",
      "better-tailwindcss/no-deprecated-classes": "error",
      "better-tailwindcss/no-unnecessary-whitespace": "error",
      ...restrictClasses(arbitraryValue),
    },
  },
  // Arbitrary values stay inside the design system, and there only where no token fits.
  { files: ["src/ui/**"], rules: restrictClasses(uiArbitraryValue) },
  {
    // Components adapt to the space they are given, not to the window: one component can sit
    // in a page, a card, or a dialog. Only page layouts may use viewport breakpoints.
    files: ["src/features/**/*.{astro,svelte}"],
    rules: restrictClasses(arbitraryValue, viewportBreakpoint, rawSpacing),
  },
  {
    files: ["src/features/**/*.ts", "src/pages/**/*.astro"],
    ignores: ["src/pages/design-system*/**", "src/pages/design-system*.astro"],
    rules: restrictClasses(arbitraryValue, rawSpacing),
  },
  { files: ["src/ui/**/*.svelte"], rules: restrictClasses(uiArbitraryValue, viewportBreakpoint) },
  {
    // prettier-plugin-tailwindcss sorts classes in Svelte and TypeScript but not in Astro files
    // with prettier-plugin-astro 1.x, so ESLint sorts them there (fixable with --fix).
    files: ["src/**/*.astro"],
    rules: { "better-tailwindcss/enforce-consistent-class-order": "error" },
  },
  {
    files: ["src/features/catalogue/BuildPreview.astro"],
    rules: {
      // The Astro adapter flags img's onerror despite the recommended img lifecycle exception.
      // Keep keyboard and pointer checks; error/load only handle image loading, not user input.
      "astro/jsx-a11y/no-noninteractive-element-interactions": [
        "error",
        {
          handlers: ["onClick", "onMouseDown", "onMouseUp", "onKeyPress", "onKeyDown", "onKeyUp"],
        },
      ],
    },
  },
  {
    files: ["src/**/*.{ts,astro,svelte}", "src/**/*.astro/*.{js,ts}"],
    plugins: {
      squid: {
        rules: {
          "import-boundaries": importBoundaries,
          "no-raw-elements": noRawElements,
          "no-raw-text": noRawText,
          "stacked-forms": stackedForms,
        },
      },
    },
    rules: {
      "squid/import-boundaries": "error",
      "no-restricted-imports": [
        "error",
        { patterns: [{ group: ["../*"], message: "Import from outside this directory with @/." }] },
      ],
    },
  },
  {
    // Formatting and cookies each have one owner. Messages format numbers and dates with
    // NUMBER() and DATETIME(), so translators control them; src/server/cookies.ts owns every
    // cookie's name and flags. The two owners are exempt.
    files: ["src/**/*.{ts,astro,svelte}"],
    ignores: ["src/locales/format.ts", "src/server/cookies.ts"],
    rules: {
      "no-restricted-globals": [
        "error",
        { name: "Intl", message: "Format inside a message with NUMBER() or DATETIME()." },
      ],
      "no-restricted-properties": [
        "error",
        ...["toLocaleString", "toLocaleDateString", "toLocaleTimeString"].map((property) => ({
          property,
          message: "Format inside a message with NUMBER() or DATETIME().",
        })),
        ...[
          ["Astro", "cookies"],
          ["context", "cookies"],
          ["document", "cookie"],
        ].map(([object, property]) => ({
          object,
          property,
          message: "Read and write cookies through src/server/cookies.ts.",
        })),
      ],
    },
  },
  {
    // Pages compose components; styling lives in src/ui, layouts, features, and the workbench.
    files: ["src/pages/**/*.astro"],
    rules: {
      "no-restricted-syntax": [
        "error",
        ...restrictedSyntax,
        {
          selector:
            "JSXAttribute[name.name='class'], JSXAttribute > JSXNamespacedName[namespace.name='class']",
          message: "Pages compose components. Move styled markup into a component.",
        },
      ],
    },
  },
  {
    files: ["src/workbench/stories/**/*.svelte"],
    rules: {
      "no-restricted-syntax": [
        "error",
        ...restrictedSyntax,
        {
          selector: ":matches(SvelteLiteral, Literal)[value=/^\\/design-system/]",
          message:
            "Build workbench destinations with its scoped navigation and pass them as props.",
        },
      ],
    },
  },
  {
    // The workbench shows fixture content, and src/ui receives its labels through props.
    files: ["src/{pages,layouts,features}/**/*.{astro,svelte}"],
    ignores: ["src/pages/design-system*", "src/pages/design-system/**"],
    rules: { "squid/no-raw-text": "error" },
  },
  {
    // Features and layouts render controls, tables, dialogs, and images through src/ui, and
    // style with utilities: scoped <style> blocks are for src/ui components only.
    files: ["src/{layouts,features}/**/*.{astro,svelte}"],
    rules: { "squid/no-raw-elements": "error" },
  },
  {
    // Fields and buttons have no outer margins, so a form's children need a Layout between them.
    files: ["src/{pages,layouts,features}/**/*.{astro,svelte}"],
    rules: { "squid/stacked-forms": "error" },
  },
  {
    files: ["tests/unit/**/*.ts"],
    ...vitest.configs.recommended,
    rules: {
      ...vitest.configs.recommended.rules,
      "vitest/consistent-test-it": ["error", { fn: "it", withinDescribe: "it" }],
      "vitest/no-conditional-tests": "error",
      "vitest/prefer-hooks-on-top": "error",
      "vitest/prefer-to-be": "error",
      "vitest/prefer-to-have-length": "error",
      "vitest/require-to-throw-message": "error",
      "@typescript-eslint/no-unsafe-assignment": "off",
      "@typescript-eslint/no-unsafe-argument": "off",
    },
  },
  {
    files: ["tests/{e2e,review,http}/**/*.ts"],
    ...playwright.configs["flat/recommended"],
    rules: {
      ...playwright.configs["flat/recommended"].rules,
      "playwright/no-commented-out-tests": "error",
      "playwright/no-skipped-test": ["error", { allowConditional: true }],
      "playwright/no-slowed-test": "error",
      "playwright/prefer-comparison-matcher": "error",
      "playwright/prefer-equality-matcher": "error",
    },
  },
  {
    files: ["tests/{e2e,review}/**/*.ts"],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          paths: [
            {
              name: "@playwright/test",
              importNames: ["test", "expect"],
              message: "Import test and expect from @tests/support/test.",
            },
          ],
        },
      ],
    },
  },
  {
    files: ["**/*.d.ts"],
    rules: {
      // Ambient declarations cannot use import statements without becoming modules.
      "@typescript-eslint/consistent-type-imports": "off",
      "@typescript-eslint/consistent-type-definitions": "off",
      "@typescript-eslint/triple-slash-reference": "off",
    },
  },
);
