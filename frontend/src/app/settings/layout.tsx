"use client";

import {
  Activity,
  Bell,
  Columns3,
  FolderKanban,
  Grid2X2,
  GitPullRequest,
  Plug,
  Send,
  Settings,
  ShieldCheck,
  Zap,
} from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { MasterDetail } from "@/components/layout/MasterDetail";

import { canOpen, fetchMe } from "@/lib/auth";
import { meKey } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

const SETTINGS_NAV = [
  {
    href: "/settings/projects",
    label: "Projects",
    description: "Members, colours, archive",
    icon: FolderKanban,
  },
  {
    href: "/settings/access",
    label: "Access",
    description: "Modules and projects per person",
    icon: ShieldCheck,
  },
  { href: "/settings/github", label: "GitHub", description: "Your review username", icon: GitPullRequest },
  {
    href: "/settings/quick-actions",
    label: "Quick actions",
    description: "Personal sidebar shortcuts",
    icon: Zap,
  },
  {
    href: "/settings/notifications",
    label: "Notifications",
    description: "Automation runs you hear about",
    icon: Bell,
  },
  {
    href: "/settings/columns",
    label: "Columns",
    description: "Project columns and staleness",
    icon: Columns3,
  },
  {
    href: "/settings/outgoing-webhooks",
    label: "Outgoing webhooks",
    description: "Cyt sends task events",
    icon: Send,
  },
  {
    href: "/settings/incoming-webhooks",
    label: "Incoming webhooks",
    description: "Services send monitoring events",
    icon: Activity,
  },
  {
    href: "/settings/services",
    label: "Services",
    description: "Infrastructure directory",
    icon: Grid2X2,
  },
  {
    href: "/settings/connections",
    label: "Connections",
    description: "MCP clients and tokens",
    icon: Plug,
  },
] as const;

export default function SettingsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const router = useRouter();
  // `/settings` redirects straight to a sub-page, so there is no "nothing
  // selected" URL for the mobile list⇄detail swap to key off. Track it locally
  // instead: the nav is a pane you can go back to, not a route (TAS-061).
  const [navOpen, setNavOpen] = useState(false);
  const { data: me } = useQuery({ queryKey: meKey(), queryFn: fetchMe });
  const nav = SETTINGS_NAV.filter((item) => me && canOpen(me, item.href));

  return (
    <MasterDetail
      railWidth="w-56 bg-muted/10"
      hasSelection={!navOpen}
      onBack={() => setNavOpen(true)}
      backLabel="Settings"
      master={
        <>
        <div className="shrink-0 h-14 px-4 border-b border-border/70 flex items-center gap-2">
          <Settings className="size-4 text-muted-foreground" />
          <span className="text-[14px] font-semibold tracking-tight">
            Settings
          </span>
        </div>
        <nav className="flex-1 min-h-0 overflow-y-auto p-2 space-y-1">
          {nav.map((item) => {
            const Icon = item.icon;
            const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
            return (
              <button
                key={item.href}
                type="button"
                onClick={() => {
                  router.push(item.href);
                  setNavOpen(false);
                }}
                className={cn(
                  "w-full rounded-md px-2.5 py-2 flex items-start gap-2.5 text-left transition-colors",
                  active
                    ? "bg-muted text-foreground"
                    : "text-muted-foreground hover:bg-muted/60 hover:text-foreground",
                )}
              >
                <Icon className="size-3.5 mt-0.5 shrink-0" />
                <span className="min-w-0">
                  <span className="block text-[12px] font-medium truncate">
                    {item.label}
                  </span>
                  <span className="block mt-0.5 text-[10px] text-muted-foreground truncate">
                    {item.description}
                  </span>
                </span>
              </button>
            );
          })}
        </nav>
        </>
      }
      detail={
        <section className="flex-1 min-w-0 min-h-0 overflow-hidden">
          {children}
        </section>
      }
    />
  );
}
