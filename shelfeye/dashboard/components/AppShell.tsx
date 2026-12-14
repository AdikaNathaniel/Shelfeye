"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { LOW_STOCK, ShelfNode, nodeLabel, timeAgo } from "@/lib/api";
import { useShelfEye } from "./DataProvider";
import {
  ActivityIcon, BoxIcon, CameraIcon, ChatIcon, LogOutIcon, Logo, OverviewIcon, SettingsIcon, ShelfIcon, SidebarCollapseIcon,
  SidebarExpandIcon,
} from "./Icons";

const NAV = [
  { href: "/", label: "Overview", icon: OverviewIcon },
  { href: "/inventory", label: "Inventory", icon: BoxIcon },
  { href: "/activity", label: "Activity", icon: ActivityIcon },
  { href: "/shelf", label: "Shelf view", icon: ShelfIcon },
  { href: "/cameras", label: "Nodes", icon: CameraIcon },
  { href: "/chat", label: "Chat", icon: ChatIcon },
  { href: "/settings", label: "Settings", icon: SettingsIcon },
];

const COLLAPSED_KEY = "shelfeye.sidebarCollapsed";

const PAGE_INFO: Record<string, { title: string; subtitle: string }> = {
  "/": { title: "Overview", subtitle: "Stock levels across all your shelves" },
  "/inventory": { title: "Inventory", subtitle: "Stock reported by each node" },
  "/activity": { title: "Activity", subtitle: "Items taken and added, as the cameras saw them" },
  "/shelf": { title: "Shelf view", subtitle: "The latest shelf photo, with red marks where boxes were taken" },
  "/cameras": { title: "Nodes", subtitle: "Node status, counts, and live view" },
  "/viewing-access": { title: "Viewing access", subtitle: "Manage who can watch each node remotely" },
  "/chat": { title: "Chat", subtitle: "Ask about stock, nodes, and recent activity" },
  "/settings": { title: "Settings", subtitle: "Shelves and your account" },
};

function initials(name: string) {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0].toUpperCase()).join("");
}

function Brand() {
  return (
    <Link href="/" className="brand">
      <Logo />
      <div>
        <div className="brand-name">ShelfEye</div>
        <div className="brand-sub">Smart shelf counting</div>
      </div>
    </Link>
  );
}

/** Shows node connectivity and links to the Nodes page. */
function DeviceStatus({ nodes, connection }: { nodes: ShelfNode[] | undefined; connection: string }) {
  if (connection === "offline") {
    return (
      <div className="status" role="status">
        <span className="dot off" />
        <strong>Server unreachable, retrying…</strong>
      </div>
    );
  }
  if (!nodes) return null;

  const online = nodes.filter((n) => n.online);
  const offline = nodes.filter((n) => !n.online);
  let tone = "off";
  let text: string;
  let detail = "";
  if (!nodes.length) {
    tone = "stale";
    text = "No nodes yet";
  } else if (!offline.length) {
    tone = "pulse";
    text = nodes.length === 1 ? `${nodeLabel(nodes[0])} online` : `All ${nodes.length} nodes online`;
  } else if (nodes.length === 1) {
    const n = nodes[0];
    text = `${nodeLabel(n)} offline`;
    detail = n.last_contact ? `last seen ${timeAgo(n.last_contact)}` : "never connected";
  } else {
    tone = online.length ? "wait" : "off";
    text = !online.length ? "All nodes offline"
      : offline.length === 1 ? `${nodeLabel(offline[0])} offline` : `${offline.length} of ${nodes.length} nodes offline`;
  }
  const title = nodes.map((n) => `${nodeLabel(n)}: ${n.online ? "online" : "offline"}`).join("\n");

  return (
    <Link href="/cameras" className={`status device-status ${tone === "pulse" ? "is-online" : "is-offline"}`}
          role="status" title={title || undefined}>
      <span className={`dot ${tone}`} />
      <strong>{text}</strong>
      {detail && <span className="status-detail">· {detail}</span>}
    </Link>
  );
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { user, data, connection, signOut } = useShelfEye();
  const lowCount = data ? data.inventory.filter((r) => r.count <= LOW_STOCK).length : 0;
  const page = PAGE_INFO[pathname] ?? PAGE_INFO["/"];
  const [collapsed, setCollapsed] = useState(false);

  // Remembered per browser. Read after mounting so the server-rendered HTML matches.
  useEffect(() => {
    try {
      if (localStorage.getItem(COLLAPSED_KEY) === "1") setCollapsed(true);
    } catch {}
  }, []);

  function toggleSidebar() {
    setCollapsed((was) => {
      try {
        localStorage.setItem(COLLAPSED_KEY, was ? "0" : "1");
      } catch {}
      return !was;
    });
  }

  const links = (className: string) =>
    NAV.map(({ href, label, icon: NavIcon }) => (
      <Link
        key={href}
        href={href}
        className={pathname === href ? `${className} active` : className}
        aria-current={pathname === href ? "page" : undefined}
        title={collapsed && className !== "tab" ? label : undefined}
      >
        <NavIcon size={className === "tab" ? 20 : 18} />
        <span className="nav-text">{label}</span>
        {href === "/inventory" && lowCount > 0 && <span className="count" aria-label={`${lowCount} low`}>{lowCount}</span>}
      </Link>
    ));

  return (
    <div className={collapsed ? "shell collapsed" : "shell"}>
      <aside className="sidebar">
        <div className="sidebar-head">
          <Brand />
          <button
            className="icon-btn collapse-btn"
            onClick={toggleSidebar}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-expanded={!collapsed}
          >
            {collapsed ? <SidebarExpandIcon /> : <SidebarCollapseIcon />}
          </button>
        </div>
        <div className="nav-label">Menu</div>
        <nav className="nav">{links("")}</nav>
        <div className="user-card">
          <div className="avatar" title={collapsed ? user.name : undefined}>{initials(user.name)}</div>
          <div className="user-name">{user.name}</div>
          <button className="icon-btn" onClick={signOut} title="Log out" aria-label="Log out">
            <LogOutIcon />
          </button>
        </div>
      </aside>

      <div className="main">
        <div className="mobile-bar">
          <Brand />
          <div className="mobile-actions">
            <DeviceStatus nodes={data?.nodes} connection={connection} />
            <button className="icon-btn" onClick={signOut} title="Log out" aria-label="Log out">
              <LogOutIcon />
            </button>
          </div>
        </div>

        <header className="topbar">
          <div>
            <h1>{page.title}</h1>
            <p>{page.subtitle}</p>
          </div>
          <DeviceStatus nodes={data?.nodes} connection={connection} />
        </header>

        <main className="content">{children}</main>
      </div>

      <nav className="tabbar">{links("tab")}</nav>
    </div>
  );
}
