import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "QueryMind",
  description: "Natural language analytics powered by Hybrid RAG.",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
