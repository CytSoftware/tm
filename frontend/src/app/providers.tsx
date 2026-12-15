"use client";

import {
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import { ReactNode, useState } from "react";
import { ThemeProvider } from "next-themes";

import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ActiveProjectProvider } from "@/lib/active-project";
import { ApiError } from "@/lib/api";
import { PaletteProvider } from "@/lib/palette";
import { SidebarProvider } from "@/lib/sidebar-state";

export function Providers({ children }: { children: ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 30_000,
            refetchOnWindowFocus: false,
            // A timed-out read (status 0) already waited READ_TIMEOUT_MS;
            // retrying it would double the wait before the error shows.
            retry: (count, error) =>
              count < 1 && !(error instanceof ApiError && error.status === 0),
          },
        },
      }),
  );

  return (
    <ThemeProvider
      attribute="class"
      defaultTheme="system"
      enableSystem
      disableTransitionOnChange
    >
      <QueryClientProvider client={queryClient}>
        <ActiveProjectProvider>
          <PaletteProvider>
            <SidebarProvider>
              <TooltipProvider delay={200}>
                {children}
                <Toaster position="bottom-right" />
              </TooltipProvider>
            </SidebarProvider>
          </PaletteProvider>
        </ActiveProjectProvider>
      </QueryClientProvider>
    </ThemeProvider>
  );
}
