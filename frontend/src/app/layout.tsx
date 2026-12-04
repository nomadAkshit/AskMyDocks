import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "AskMyDocs — Chat with Your PDFs",
  description: "Upload PDF documents and ask questions answered with exact page citations.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="h-screen overflow-hidden antialiased bg-gray-950 text-gray-100">
        {children}
      </body>
    </html>
  );
}
