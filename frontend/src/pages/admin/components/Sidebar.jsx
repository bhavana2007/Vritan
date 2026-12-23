import NavItemTooltip from "../../../components/NavItemTooltip";
import { getNavDescription } from "../../../config/stakeholderNavDescriptions";

export function Sidebar({ activeTab, setActiveTab, user, onLogout }) {
  const menuItems = [
    { id: "dashboard", label: "Overview", icon: "📊" },
    { id: "verification", label: "Verification", icon: "🛡️" },
    { id: "accounts", label: "Stakeholders", icon: "👥" },
    { id: "organizations", label: "Organizations", icon: "🏥" },
    { id: "audit", label: "Audit log", icon: "📜" },
    { id: "integrity", label: "Data integrity", icon: "🔎" },
    { id: "health", label: "System health", icon: "⚡" },
    { id: "settings", label: "Settings", icon: "⚙️" },
  ];

  return (
    <aside className="flex shrink-0 flex-col border-b border-slate-200 bg-white text-slate-700 lg:h-screen lg:w-64 lg:border-b-0 lg:border-r">
      <div className="p-6 border-b border-slate-200 flex items-center gap-3">
        <img src="/logo.png" alt="Vritan" className="h-9 w-9 object-contain" />
        <div>
          <h2 className="text-base font-extrabold text-slate-900 tracking-wide leading-none">VRITAN Core</h2>
          <span className="text-[10px] font-bold text-slate-500 uppercase tracking-widest mt-1 block">Super Portal</span>
        </div>
      </div>

      <nav aria-label="Governance" className="grid grid-cols-2 gap-1.5 px-3 py-3 sm:grid-cols-3 md:grid-cols-4 lg:block lg:flex-1 lg:space-y-1.5 lg:overflow-y-auto lg:px-4 lg:py-6">
        {menuItems.map((item) => {
          const desc = getNavDescription("admin", item.id);
          return (
            <NavItemTooltip key={item.id} title={desc?.title || item.label} description={desc?.description}>
              <button
                onClick={() => setActiveTab(item.id)}
                aria-current={activeTab === item.id ? "page" : undefined}
                className={`w-full min-w-0 flex items-center gap-1.5 lg:gap-3 px-2 lg:px-4 py-2.5 lg:py-3 rounded-xl text-[11px] sm:text-xs font-bold transition-all ${
                  activeTab === item.id
                    ? "bg-blue-50 text-blue-800 border border-blue-200 shadow-sm"
                    : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                }`}
              >
                <span className="text-sm lg:text-base shrink-0" aria-hidden="true">{item.icon}</span>
                <span className="min-w-0 text-left leading-tight break-words lg:truncate">{item.label}</span>
              </button>
            </NavItemTooltip>
          );
        })}
      </nav>

      <div className="p-5 border-t border-slate-200 bg-slate-50/70">
        <div className="flex items-center gap-3 mb-4">
          <div className="h-8 w-8 rounded-full bg-blue-50 border border-blue-200 flex items-center justify-center text-xs font-bold text-blue-700">
            A
          </div>
          <div className="min-w-0 flex-1">
            <p className="text-xs font-bold text-slate-900 truncate">Administrator</p>
            <p className="text-[10px] text-slate-500 truncate">{user?.email}</p>
          </div>
        </div>
        <button
          onClick={onLogout}
          className="w-full py-2 bg-white hover:bg-red-50 hover:text-red-700 hover:border-red-200 text-xs font-bold rounded-xl border border-slate-200 transition-all text-slate-600"
        >
          Sign Out
        </button>
      </div>
    </aside>
  );
}
