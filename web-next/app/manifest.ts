import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return {
    id: "/",
    name: "Venom",
    short_name: "Venom",
    start_url: process.env.NEXT_PUBLIC_FEATURE_CHAT2 === "true" ? "/chat2" : "/",
    scope: "/",
    display: "standalone",
    background_color: "#070d18",
    theme_color: "#070d18",
    icons: [
      { src: "/venom-icon-192.png", sizes: "192x192", type: "image/png" },
      { src: "/venom-icon-512.png", sizes: "512x512", type: "image/png" },
    ],
  };
}
