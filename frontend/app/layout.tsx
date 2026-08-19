import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Reach Copilot",
  description: "Discover, rank, and track AI-engineering posts & jobs. You engage — it never auto-posts.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
