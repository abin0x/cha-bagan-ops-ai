import type { NextConfig } from "next";

const config: NextConfig = {
  poweredByHeader: false,
  devIndicators: false,
  async headers() {
    return [{
      source: "/:section(incidents|replays|platform-health)/:rest*",
      headers: [{ key: "Cache-Control", value: "private, no-store" }],
    }];
  },
};

export default config;
