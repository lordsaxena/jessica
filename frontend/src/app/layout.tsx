import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "J.E.S.S.I.C.A. // OpenJarvis",
  description: "J.E.S.S.I.C.A. local-first AI interface",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}