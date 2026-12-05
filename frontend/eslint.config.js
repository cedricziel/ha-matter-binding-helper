import tsPlugin from "@typescript-eslint/eslint-plugin";

// typescript-eslint loads the TypeScript compiler API via `require("typescript")`.
// TypeScript 7 ships no JS API, so `typescript` is aliased to
// @typescript/typescript6 in package.json (the TS team's recommended setup),
// while the TS 7 compiler is installed as @typescript/native and provides `tsc`.
export default [
  { ignores: ["dist/**", "node_modules/**"] },
  ...tsPlugin.configs["flat/recommended"],
];
