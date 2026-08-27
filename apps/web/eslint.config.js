import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import globals from "globals";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "coverage"] },
  js.configs.recommended,
  ...tseslint.configs.strictTypeChecked,
  // The flat config itself is plain JS and is not in the TS project, so the
  // type-aware rules cannot run on it. Disabling them for .js files is the
  // documented approach and is narrower than pulling the file into tsconfig.
  {
    files: ["**/*.js"],
    extends: [tseslint.configs.disableTypeChecked],
  },
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
      parserOptions: {
        projectService: true,
        tsconfigRootDir: import.meta.dirname,
      },
    },
    plugins: {
      "react-hooks": reactHooks,
      "react-refresh": reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      "react-refresh/only-export-components": [
        "warn",
        { allowConstantExport: true },
      ],
      /*
       * Spec §4: "Zero inline styles in feature components -- enforce with a
       * lint rule."
       *
       * Targets object literals specifically, not the style attribute itself.
       * The rule exists to stop visual *decisions* being made in JSX outside
       * the token system. Data-driven geometry -- a progress fill, a playhead
       * position -- is a value rather than a decision, and cannot be a static
       * class. That goes through cssVars(), which sets custom properties and
       * leaves the component stylesheet to decide what the number means.
       */
      "no-restricted-syntax": [
        "error",
        {
          selector:
            "JSXAttribute[name.name='style'] > JSXExpressionContainer > ObjectExpression",
          message:
            "Inline style objects are not allowed (spec §4). Use a CSS class, or " +
            "cssVars() if a runtime value must reach CSS.",
        },
      ],
    },
  },
);
