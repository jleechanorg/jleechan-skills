import { readFileSync } from "node:fs";
import { defineConfig } from "vite";
export default defineConfig({
  resolve: { alias: { "react-native": "react-native-web" } },
  define: { __DEV__: false },
  plugins: [
    {
      name: "mairon-art",
      generateBundle() {
        this.emitFile({
          type: "asset",
          fileName: "portrait.png",
          source: readFileSync(
            new URL(
              "../Assets.xcassets/MaironPortrait.imageset/Portrait.png",
              import.meta.url,
            ),
          ),
        });
      },
    },
  ],
});
