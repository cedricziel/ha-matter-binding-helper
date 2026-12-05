import resolve from "@rollup/plugin-node-resolve";
import esbuild from "rollup-plugin-esbuild";
import terser from "@rollup/plugin-terser";

const production = !process.env.ROLLUP_WATCH;

// TypeScript 7 (native compiler) no longer exposes the JS compiler API that
// @rollup/plugin-typescript relies on, so transpilation is done by esbuild.
// esbuild reads experimentalDecorators / useDefineForClassFields from
// tsconfig.json, which Lit's legacy decorators depend on.
// Type checking is done separately by `npm run typecheck` (tsc).
export default {
  input: "src/matter-binding-panel.ts",
  output: {
    file: "../custom_components/matter_binding_helper/frontend/matter-binding-panel.js",
    format: "es",
    sourcemap: !production,
  },
  plugins: [
    resolve({
      browser: true,
    }),
    esbuild({
      tsconfig: "./tsconfig.json",
      target: "es2021",
      sourceMap: !production,
    }),
    production && terser(),
  ],
};
