import StellaChatPage from "@/components/StellaChatPage";
import { Sidebar } from "@/components/ui/modern-side-bar";

export default function StellaPage() {
  return (
    <div className="modern-dashboard">
      <Sidebar>
        <StellaChatPage />
      </Sidebar>
    </div>
  );
}
