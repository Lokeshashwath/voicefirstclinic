import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Inter, Noto_Sans_Devanagari, Noto_Sans_Kannada } from "next/font/google";

import { Providers } from "./providers";
import "./globals.css";

const inter = Inter({ variable: "--font-inter", subsets: ["latin"] });
// Patient names and clinical text may be in Kannada or Devanagari script.
const kannada = Noto_Sans_Kannada({ variable: "--font-noto-kannada", subsets: ["kannada"], weight: ["400", "600"] });
const devanagari = Noto_Sans_Devanagari({
  variable: "--font-noto-devanagari",
  subsets: ["devanagari"],
  weight: ["400", "600"],
});

export const metadata: Metadata = {
  title: { default: "AI Clinical Copilot", template: "%s · AI Clinical Copilot" },
  description: "Voice-first clinical assistant for doctors, clinics and hospitals.",
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={`${inter.variable} ${kannada.variable} ${devanagari.variable} h-full antialiased`}>
      {/* Browser extensions add attributes to <body> before React loads; ignore only those mismatches. */}
      <body className="min-h-full bg-background font-sans text-foreground" suppressHydrationWarning>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
