// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { defineConfig } from "vite"
import react from "@vitejs/plugin-react"
import path from "path"
import { viteStaticCopy } from "vite-plugin-static-copy"

// Vendored DCV SDK shipped inside bedrock-agentcore (used by the browser live view)
const dcvSdkDir = path.resolve(
  __dirname,
  "node_modules/bedrock-agentcore/dist/src/tools/browser/live-view/nice-dcv-web-client-sdk"
)
// Path segments above dcvjs-esm/ and dcv-ui/ to drop so they land at the build root
const dcvStripBase = dcvSdkDir.split(path.sep).length - __dirname.split(path.sep).length

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [
    react(),
    viteStaticCopy({
      targets: [
        {
          src: path.resolve(dcvSdkDir, "dcvjs-esm"),
          dest: "nice-dcv-web-client-sdk",
          rename: { stripBase: dcvStripBase },
        },
        {
          src: path.resolve(dcvSdkDir, "dcv-ui"),
          dest: "nice-dcv-web-client-sdk",
          rename: { stripBase: dcvStripBase },
        },
      ],
    }),
  ],

  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
      // Bare specifiers imported by the DCV live view
      dcv: path.resolve(dcvSdkDir, "dcvjs-esm/dcv.js"),
      "dcv-ui": path.resolve(dcvSdkDir, "dcv-ui/dcv-ui.js"),
    },
  },

  build: {
    outDir: "build",
    sourcemap: true,
    rollupOptions: {
      output: {
        // Vite 8 uses the rolldown bundler, which requires manualChunks to be a
        // function — the object form is no longer supported and fails at build.
        manualChunks(id: string) {
          if (id.includes("node_modules")) {
            if (/[\\/]node_modules[\\/](react|react-dom|react-router-dom)[\\/]/.test(id))
              return "react-vendor"
            if (id.includes("@radix-ui") || id.includes("radix-ui")) return "ui-vendor"
            if (id.includes("react-oidc-context") || id.includes("aws-amplify"))
              return "auth-vendor"
          }
        },
      },
    },
  },

  server: {
    port: 3000,
    open: true,
  },
})
