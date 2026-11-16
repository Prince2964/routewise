import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // @routewise/shared ships raw TypeScript; let Next compile it.
  transpilePackages: ["@routewise/shared"],
};

export default nextConfig;
