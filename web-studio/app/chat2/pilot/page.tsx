import { notFound } from "next/navigation";
import { loadStudioPilot } from "@/lib/studio-pilot.server";
import "./pilot.css";

export const metadata = { title: "Smart Life | Venom Studio" };

export default async function StudioPilotPage() {
  const SmartLife = await loadStudioPilot();
  if (!SmartLife) notFound();
  return <SmartLife />;
}
