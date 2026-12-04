import type { Metadata, Viewport } from "next";
import { cookies } from "next/headers";
import "@fontsource-variable/inter";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "./globals.css";
import { SITE } from "@/config/site";

export const metadata: Metadata = {
  title: { default: `${SITE.name} · ${SITE.product}`, template: `%s · ${SITE.name}` },
  description: SITE.description,
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#0b1411" },
    { media: "(prefers-color-scheme: dark)", color: "#0a0d0c" },
  ],
};

/** Document shell only: fonts, global styles and the theme chosen on the server (no flash). */
export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const raw = (await cookies()).get("cb_theme")?.value;
  const theme = raw === "light" || raw === "dark" ? raw : undefined;
  return (
    <html lang="en" data-theme={theme} suppressHydrationWarning>
      <body>{children}</body>
    </html>
  );
}
