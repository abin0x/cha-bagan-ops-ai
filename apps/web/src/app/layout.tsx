import type { Metadata } from "next";
import { Suspense } from "react";
import { ConsoleShell } from "@/components/ConsoleShell";
import "@fontsource-variable/inter";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "CHA-BAGAN OPS AI", template: "%s | CHA-BAGAN OPS AI" },
  description: "Incident response and recovery verification for Kolapata Pay.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>
        <a className="skip-link" href="#main-content">Skip to content</a>
        <Suspense fallback={<main id="main-content" className="boot">{children}</main>}>
          <ConsoleShell>{children}</ConsoleShell>
        </Suspense>
      </body>
    </html>
  );
}
