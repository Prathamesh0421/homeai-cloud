/** AppShell: full-width navy top bar (brand + user), sidebar nav below,
 * mobile drawer. Nav items/routes unchanged. */

import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AudioLines,
  Bell,
  BookOpen,
  Building2,
  Cpu,
  Database,
  Film,
  LayoutDashboard,
  type LucideIcon,
  LogOut,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Radio,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  Users,
} from "lucide-react";
import { useAuth, landingForRole, type Role } from "../auth/AuthProvider";
import { listAlerts } from "../api/c2";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

type NavGroup = "monitor" | "configure" | "admin";

interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  roles: Role[];
  group: NavGroup;
  badge?: "open-alerts";
}

const NAV: NavItem[] = [
  // Monitor
  { to: "/home/overview", label: "Home overview", icon: Activity, roles: ["house_owner"], group: "monitor" },
  { to: "/alerts", label: "Alerts", icon: Bell, roles: ["house_owner", "cloud_staff"], group: "monitor", badge: "open-alerts" },
  { to: "/home/feeds", label: "My feeds", icon: Radio, roles: ["house_owner"], group: "monitor" },
  { to: "/iot/feeds", label: "Camera feeds", icon: Radio, roles: ["iot_staff", "cloud_staff"], group: "monitor" },
  { to: "/home/clips", label: "Clip library", icon: Film, roles: ["house_owner"], group: "monitor" },
  { to: "/iot/clips", label: "Clip library", icon: Film, roles: ["iot_staff", "cloud_staff"], group: "monitor" },
  { to: "/ops/dashboard", label: "System dashboard", icon: LayoutDashboard, roles: ["cloud_staff"], group: "monitor" },
  { to: "/ops/activity", label: "Activity", icon: Activity, roles: ["cloud_staff"], group: "monitor" },
  // Configure
  { to: "/home/settings", label: "Services & settings", icon: Settings, roles: ["house_owner", "cloud_staff"], group: "configure" },
  { to: "/iot/houses", label: "Houses & rooms", icon: Building2, roles: ["iot_staff", "cloud_staff"], group: "configure" },
  { to: "/ops/alert-rules", label: "Alert rules", icon: SlidersHorizontal, roles: ["cloud_staff"], group: "configure" },
  { to: "/ops/models", label: "Model Management", icon: Cpu, roles: ["cloud_staff"], group: "configure" },
  { to: "/ops/classify", label: "Test classify", icon: AudioLines, roles: ["cloud_staff"], group: "configure" },
  // Admin
  { to: "/ops/tenants", label: "Tenants & users", icon: Users, roles: ["cloud_staff"], group: "admin" },
  { to: "/ops/records", label: "Records", icon: Database, roles: ["cloud_staff"], group: "admin" },
  { to: "/ops/integrity", label: "Integrity", icon: ShieldCheck, roles: ["cloud_staff"], group: "admin" },
  { to: "/ops/dictionary", label: "Data dictionary", icon: BookOpen, roles: ["cloud_staff"], group: "admin" },
];

const GROUP_LABEL: Record<NavGroup, string> = {
  monitor: "Monitor",
  configure: "Configure",
  admin: "Admin",
};

const ROLE_LABEL: Record<Role, string> = {
  house_owner: "Home owner",
  iot_staff: "IoT staff",
  cloud_staff: "Cloud staff",
};

const SIDEBAR_COLLAPSED_KEY = "homeai.sidebar.collapsed";

/** Login brand radials — layered on the shell's navy→blue diagonal. */
const FRAME_RADIALS =
  "radial-gradient(90% 70% at 0% 0%, rgba(96,165,250,0.28), transparent 55%)," +
  "radial-gradient(80% 60% at 100% 100%, rgba(15,23,42,0.45), transparent 50%)";

function initials(email: string): string {
  const name = email.split("@")[0].split(/[._-]/);
  return ((name[0]?.[0] ?? "") + (name[1]?.[0] ?? name[0]?.[1] ?? "")).toUpperCase() || "?";
}

function NavItemLink({
  item,
  openCount,
  collapsed,
  onNavigate,
}: {
  item: NavItem;
  openCount: number;
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  const Icon = item.icon;
  const showBadge = item.badge === "open-alerts" && openCount > 0;
  const badgeText = openCount > 99 ? "99+" : String(openCount);

  const link = (
    <NavLink
      to={item.to}
      title={collapsed ? item.label : undefined}
      onClick={() => onNavigate?.()}
      className={({ isActive }) =>
        cn(
          "group relative flex items-center overflow-hidden rounded-lg text-sm transition-colors duration-150",
          collapsed ? "justify-center px-0 py-2.5" : "gap-2.5 py-2 pl-3 pr-2.5",
          isActive
            ? "bg-white/15 font-medium text-white shadow-[inset_0_0_0_1px_rgba(255,255,255,0.08)]"
            : "text-blue-50/90 hover:bg-white/10 hover:text-white",
        )
      }
    >
      {({ isActive }) => (
        <>
          {!collapsed && isActive && (
            <span
              aria-hidden="true"
              className="absolute left-1.5 top-2 bottom-2 w-[3px] rounded-full bg-white"
            />
          )}
          <Icon
            className={cn(
              "h-[1.125rem] w-[1.125rem] shrink-0",
              !collapsed && isActive && "ml-1",
              isActive ? "text-white" : "text-blue-100/80 group-hover:text-white",
            )}
            aria-hidden="true"
          />
          {!collapsed && (
            <>
              <span className="flex-1 truncate tracking-tight">{item.label}</span>
              {showBadge && (
                <span className="tnum inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-sev-critical px-1.5 text-[11px] font-semibold text-white">
                  {badgeText}
                </span>
              )}
            </>
          )}
          {collapsed && showBadge && (
            <span
              aria-label={`${openCount} open alerts`}
              className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-sev-critical ring-2 ring-[#1e3a8a]"
            />
          )}
        </>
      )}
    </NavLink>
  );

  if (!collapsed) return link;

  return (
    <Tooltip delayDuration={200}>
      <TooltipTrigger asChild>{link}</TooltipTrigger>
      <TooltipContent side="right" className="flex items-center gap-2">
        {item.label}
        {showBadge && (
          <span className="tnum rounded-full bg-sev-critical px-1.5 text-[10px] font-semibold text-white">
            {badgeText}
          </span>
        )}
      </TooltipContent>
    </Tooltip>
  );
}

function SidebarNav({
  groups,
  items,
  openCount,
  collapsed,
  onNavigate,
  showCollapseToggle,
  onToggleCollapse,
}: {
  groups: NavGroup[];
  items: NavItem[];
  openCount: number;
  collapsed: boolean;
  onNavigate?: () => void;
  showCollapseToggle?: boolean;
  onToggleCollapse?: () => void;
}) {
  return (
    <div className="relative flex h-full min-h-0 flex-col">
      <nav
        className={cn(
          "relative flex-1 space-y-5 overflow-y-auto overflow-x-hidden py-4",
          collapsed ? "px-2" : "px-3",
        )}
        aria-label="Primary"
      >
        {groups.map((group) => (
          <div key={group} className="space-y-1">
            {!collapsed && (
              <div className="px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-[0.12em] text-blue-100/65">
                {GROUP_LABEL[group]}
              </div>
            )}
            {collapsed && <div className="mx-auto mb-1 h-px w-6 bg-white/15" aria-hidden="true" />}
            <div className="space-y-0.5">
              {items
                .filter((i) => i.group === group)
                .map((item) => (
                  <NavItemLink
                    key={item.to}
                    item={item}
                    openCount={openCount}
                    collapsed={collapsed}
                    onNavigate={onNavigate}
                  />
                ))}
            </div>
          </div>
        ))}
      </nav>

      {showCollapseToggle && onToggleCollapse && (
        <div className={cn("relative border-t border-white/10", collapsed ? "px-2 py-3" : "px-3 py-3")}>
          <button
            type="button"
            onClick={onToggleCollapse}
            className={cn(
              "flex w-full items-center rounded-lg text-sm text-blue-50/85 transition-colors hover:bg-white/10 hover:text-white",
              collapsed ? "justify-center py-2.5" : "gap-2.5 px-2.5 py-2",
            )}
            aria-expanded={!collapsed}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? (
              <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
            ) : (
              <>
                <PanelLeftClose className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span className="text-xs font-medium tracking-tight">Collapse</span>
              </>
            )}
          </button>
        </div>
      )}
    </div>
  );
}

export function AppShell() {
  const { session, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === "1";
    } catch {
      return false;
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_COLLAPSED_KEY, collapsed ? "1" : "0");
    } catch {
      /* ignore quota / private mode */
    }
  }, [collapsed]);

  // Close the mobile drawer after a route change.
  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  const canPollOpenAlerts =
    session?.role === "house_owner" || session?.role === "cloud_staff";
  const openAlerts = useQuery({
    queryKey: ["c2", "alerts", "open-count", "badge"],
    queryFn: () => listAlerts({ status: ["open", "acknowledged"], page: 1, pageSize: 1 }),
    refetchInterval: 15_000,
    enabled: Boolean(session) && canPollOpenAlerts,
  });

  // Footer "Live · updated Xs ago" — shared across pages (ticker is not aria-live).
  const [updatedAgo, setUpdatedAgo] = useState<number | null>(null);
  useEffect(() => {
    if (!openAlerts.dataUpdatedAt) return;
    setUpdatedAgo(0);
    const t = window.setInterval(() => {
      setUpdatedAgo(Math.max(0, Math.round((Date.now() - openAlerts.dataUpdatedAt) / 1000)));
    }, 1000);
    return () => window.clearInterval(t);
  }, [openAlerts.dataUpdatedAt]);

  if (!session) return null;

  const items = NAV.filter((n) => n.roles.includes(session.role));
  const groups: NavGroup[] = (["monitor", "configure", "admin"] as NavGroup[]).filter((g) =>
    items.some((i) => i.group === g),
  );
  const openCount = openAlerts.data?.meta.total ?? 0;

  async function handleLogout() {
    await logout();
    navigate("/login", { replace: true });
  }

  return (
    <TooltipProvider delayDuration={200}>
      {/* Blue frame is fixed (h-screen); only the white card content scrolls. */}
      <div className="relative flex h-screen flex-col overflow-hidden bg-gradient-to-br from-[#1e3a8a] to-[#2b44a8]">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 opacity-90"
          style={{ background: FRAME_RADIALS }}
        />
        <header className="relative z-30 flex h-16 shrink-0 items-center justify-between gap-3 bg-transparent px-3 text-white sm:px-5">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              className="inline-flex h-9 w-9 items-center justify-center rounded-md text-white/90 transition-colors hover:bg-white/10 hover:text-white md:hidden"
              aria-label="Open navigation"
              onClick={() => setMobileOpen(true)}
            >
              <Menu className="h-5 w-5" aria-hidden="true" />
            </button>

            <span
              aria-hidden="true"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-white/10 text-sm font-semibold tracking-tight text-white ring-1 ring-white/15"
            >
              H
            </span>
            <div className="min-w-0">
              <div className="truncate text-sm font-semibold tracking-tight text-white sm:text-[15px]">
                HomeAI Cloud
              </div>
              <div className="truncate text-[11px] leading-tight text-blue-100/75">
                Smart-home monitoring
              </div>
            </div>
          </div>

          <DropdownMenu open={menuOpen} onOpenChange={setMenuOpen}>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="flex shrink-0 items-center gap-2.5 rounded-full py-1 pl-1 pr-2 text-sm text-white/90 transition-colors hover:bg-white/10 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/30"
              >
                <Avatar className="border-white/20 bg-white/10">
                  <AvatarFallback className="bg-transparent text-white">
                    {initials(session.email)}
                  </AvatarFallback>
                </Avatar>
                <span className="hidden text-left sm:block">
                  <span className="block text-xs font-medium text-white">
                    {ROLE_LABEL[session.role]}
                  </span>
                  <span className="block max-w-[12rem] truncate text-[11px] text-blue-100/70">
                    {session.email}
                  </span>
                </span>
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuLabel>{session.email}</DropdownMenuLabel>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={handleLogout} className="gap-2 text-danger">
                <LogOut className="h-4 w-4" aria-hidden="true" />
                Sign out
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </header>

        <div className="relative flex min-h-0 flex-1">
          <aside
            className={cn(
              "hidden h-full shrink-0 flex-col overflow-y-auto bg-transparent text-white/90 transition-[width] duration-200 ease-out md:flex",
              collapsed ? "w-[4.25rem]" : "w-[260px]",
            )}
          >
            <SidebarNav
              groups={groups}
              items={items}
              openCount={openCount}
              collapsed={collapsed}
              showCollapseToggle
              onToggleCollapse={() => setCollapsed((c) => !c)}
            />
          </aside>

          <main className="relative mx-3 mb-3 flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-3xl bg-canvas shadow-[0_8px_30px_-12px_rgba(15,23,42,0.45)] md:ml-0 md:mr-3">
            <div className="min-h-0 flex-1 overflow-auto p-6 sm:p-8">
              <Outlet />
            </div>
            <footer className="flex shrink-0 items-center justify-between border-t border-border/70 px-6 py-3 text-xs text-muted sm:px-8">
              <span>HomeAI Cloud · CMPE 281</span>
              <span className="inline-flex items-center gap-1.5">
                <span className="relative flex h-1.5 w-1.5" aria-hidden="true">
                  <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-success/60" />
                  <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-success" />
                </span>
                {openAlerts.isFetching ? (
                  <span aria-live="polite">Refreshing…</span>
                ) : updatedAgo === null ? (
                  <span>Live</span>
                ) : (
                  <span>Live · updated {updatedAgo}s ago</span>
                )}
              </span>
            </footer>
          </main>
        </div>

        <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
          <SheetContent
            side="left"
            className="w-[16.5rem] max-w-[85vw] border-0 bg-gradient-to-br from-[#1e3a8a] to-[#2b44a8] p-0 text-white [&>button]:text-white/80 [&>button]:hover:text-white"
          >
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 opacity-90"
              style={{ background: FRAME_RADIALS }}
            />
            <SheetTitle className="sr-only">Navigation</SheetTitle>
            <div className="relative flex h-full flex-col pt-2">
              <SidebarNav
                groups={groups}
                items={items}
                openCount={openCount}
                collapsed={false}
                onNavigate={() => setMobileOpen(false)}
              />
            </div>
          </SheetContent>
        </Sheet>
      </div>
    </TooltipProvider>
  );
}

export { landingForRole };
// Re-export icon for Records nav reuse if needed elsewhere.
export { Database };
