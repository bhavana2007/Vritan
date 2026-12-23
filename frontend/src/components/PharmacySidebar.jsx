import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  Building2,
  ClipboardList,
  FilePlus2,
  LogOut,
  Menu,
  Package,
  RefreshCw,
  X,
} from "lucide-react";
import { useAuth } from "../hooks/useAuth";
import NotificationBell from "./NotificationBell";
import NavItemTooltip from "./NavItemTooltip";
import { getNavDescription } from "../config/stakeholderNavDescriptions";

const MENU_ITEMS = [
  { id: "dashboard", label: "Queue & Dispensing", path: "/pharmacy/dashboard", Icon: ClipboardList },
  { id: "alternatives", label: "Substitution Requests", path: "/pharmacy/alternatives", Icon: RefreshCw },
  { id: "inventory", label: "Inventory Batches", path: "/pharmacy/inventory", Icon: Package },
  { id: "manual", label: "Manual Prescription", path: "/pharmacy/manual-entry", Icon: FilePlus2 },
];

export default function PharmacySidebar({ currentPage }) {
  const navigate = useNavigate();
  const { user, logout } = useAuth();
  const location = useLocation();
  const [mobileOpen, setMobileOpen] = useState(false);

  const displayName = user?.name || user?.email || "Pharmacist";

  const handleLogout = () => {
    logout();
    navigate("/", { replace: true });
  };

  const sidebarContent = (
    <div className="flex h-full flex-col border-r border-slate-200 bg-white text-slate-700">
      <div className="flex items-center justify-between border-b border-slate-200 p-5 pr-12 lg:pr-5">
        <div className="flex items-center gap-3">
          <img src="/logo.png" alt="Vritan" className="h-9 w-9 object-contain" />
          <div>
            <p className="text-[10px] font-bold uppercase tracking-wider text-blue-700">
              Vritan Pharmacy
            </p>
            <p className="text-sm font-extrabold text-slate-900">Dispensary Portal</p>
          </div>
        </div>
        <NotificationBell roleBasePath="/pharmacy" />
      </div>

      <nav className="flex-1 space-y-1.5 overflow-y-auto p-4">
        {MENU_ITEMS.map(({ id, label, path, Icon }) => {
          const isActive = currentPage === id || location.pathname === path;
          const desc = getNavDescription("pharmacist", id);
          return (
            <NavItemTooltip key={id} title={desc?.title || label} description={desc?.description}>
              <button
                type="button"
                onClick={() => {
                  navigate(path);
                  setMobileOpen(false);
                }}
                className={`flex w-full items-center gap-3 rounded-xl px-3.5 py-2.5 text-left text-sm transition-all duration-150 ${
                  isActive
                    ? "border border-blue-200 bg-blue-50 font-bold text-blue-800 shadow-sm"
                    : "font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                }`}
              >
                <Icon className={`h-4 w-4 shrink-0 ${isActive ? "text-blue-700" : "text-slate-400"}`} />
                <span className="truncate">{label}</span>
              </button>
            </NavItemTooltip>
          );
        })}

        <div className="pt-3 mt-3 border-t border-slate-100">
          <NavItemTooltip
            title={getNavDescription("pharmacist", "account")?.title || "Account & Workspaces"}
            description={getNavDescription("pharmacist", "account")?.description}
          >
            <Link
              to="/account"
              onClick={() => setMobileOpen(false)}
              className="flex items-center gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium text-slate-600 transition hover:bg-slate-50 hover:text-slate-900"
            >
              <Building2 className="h-4 w-4 shrink-0 text-slate-400" />
              <span className="truncate">Account &amp; Workspaces</span>
            </Link>
          </NavItemTooltip>
        </div>
      </nav>

      <div className="border-t border-slate-200 bg-slate-50/70 p-4">
        <div className="mb-3 flex items-center gap-3 px-1">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-blue-200 bg-blue-50 text-sm font-bold text-blue-700">
            {displayName.charAt(0).toUpperCase()}
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-xs font-bold text-slate-900">{displayName}</p>
            <p className="truncate text-[11px] font-medium text-slate-500">Verified Pharmacy</p>
          </div>
        </div>

        <button
          type="button"
          onClick={handleLogout}
          className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs font-bold text-red-600 transition hover:bg-red-50"
        >
          <LogOut className="h-4 w-4 shrink-0" />
          <span>Logout</span>
        </button>
      </div>
    </div>
  );

  return (
    <>
      <div className="fixed left-0 right-0 top-0 z-30 flex h-16 items-center justify-between border-b border-slate-200 bg-white px-4 lg:hidden">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setMobileOpen(true)}
            aria-label="Open pharmacy navigation"
            className="rounded-lg border border-slate-200 p-2 text-slate-700 hover:bg-slate-50"
          >
            <Menu className="h-5 w-5" />
          </button>
          <div className="flex items-center gap-2">
            <img src="/logo.png" alt="Vritan" className="h-7 w-7 object-contain" />
            <span className="text-sm font-bold text-slate-900">Pharmacy Portal</span>
          </div>
        </div>
        <NotificationBell roleBasePath="/pharmacy" />
      </div>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-900/40 backdrop-blur-xs"
            onClick={() => setMobileOpen(false)}
          />
          <div className="relative z-10 h-full w-64">
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              aria-label="Close pharmacy navigation"
              className="absolute right-3 top-4 rounded-lg p-1.5 text-slate-500 hover:bg-slate-100"
            >
              <X className="h-4 w-4" />
            </button>
            {sidebarContent}
          </div>
        </div>
      )}

      <aside className="fixed left-0 top-0 z-40 hidden h-screen w-64 lg:block">
        {sidebarContent}
      </aside>
    </>
  );
}
