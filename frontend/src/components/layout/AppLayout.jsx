import { useState } from "react";
import { Outlet } from "react-router-dom";
import { Github } from "lucide-react";
import Sidebar from "./Sidebar.jsx";
import Topbar from "./Topbar.jsx";
import { developerProfile } from "../../utils/constants.js";

export default function AppLayout({ health, onRefreshHealth, onLogout, notify }) {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  return (
    <div className="app-shell min-h-screen">
      <Sidebar
        collapsed={collapsed}
        onToggle={() => setCollapsed((value) => !value)}
        mobileOpen={mobileOpen}
        onNavigate={() => setMobileOpen(false)}
      />
      <div className={`app-main ${collapsed ? "app-main-wide" : ""}`}>
        <Topbar
          health={health}
          onLogout={onLogout}
          onRefreshHealth={onRefreshHealth}
          onOpenMobileNav={() => setMobileOpen(true)}
        />
        <div className="page-scroll"><Outlet context={{ notify, health }} /></div>
        <footer className="developer-credit" aria-label="Developer credit">
          <span>Developed by</span>
          <a
            className="developer-credit-link"
            href={developerProfile.githubUrl}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={`${developerProfile.name} on GitHub`}
          >
            {developerProfile.name}
            <Github size={13} aria-hidden="true" />
          </a>
        </footer>
      </div>
    </div>
  );
}
