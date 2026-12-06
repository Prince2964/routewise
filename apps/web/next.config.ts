import path from "node:path";

import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // @routewise/shared ships raw TypeScript; let Next compile it.
  transpilePackages: ["@routewise/shared"],
  // The console's image (apps/web/Dockerfile, #124): a self-contained server with only the files
  // it needs. Traced from the repo root so the workspace package comes along. Off for
  // `next start` (dev, e2e), which doesn't run standalone output.
  ...(process.env.NEXT_OUTPUT === "standalone"
    ? { output: "standalone", outputFileTracingRoot: path.join(import.meta.dirname, "../..") }
    : {}),
};

export default nextConfig;
