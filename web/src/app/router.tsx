import { createBrowserRouter, Outlet } from "react-router-dom";
import { AppShell } from "./AppShell";
import { JobErrorFallback } from "@/components/JobErrorFallback";
import { JobFrame } from "@/features/job";
import {
  BenchmarkRoute,
  ClaimDetailRoute,
  HistoryRoute,
  JobOverviewRoute,
  LandingPlaceholderRoute,
  MethodologyRoute,
  NotFoundRoute,
  OverlaysRoute,
  ReportRoute,
  ResultsRoute,
  ReviewRoute,
  RunRoute,
  SettingsRoute,
  SubmitRoute,
} from "@/routes/Routes";

function ShellLayout() {
  return (
    <AppShell>
      <Outlet />
    </AppShell>
  );
}

export const router = createBrowserRouter([
  {
    path: "/",
    element: <LandingPlaceholderRoute />,
  },
  {
    element: <ShellLayout />,
    children: [
      { path: "/check", element: <SubmitRoute /> },
      { path: "/jobs", element: <HistoryRoute /> },
      {
        path: "/jobs/:jobId",
        element: <JobFrame />,
        errorElement: <JobErrorFallback />,
        children: [
          { index: true, element: <JobOverviewRoute /> },
          { path: "review", element: <ReviewRoute /> },
          { path: "run", element: <RunRoute /> },
          { path: "results", element: <ResultsRoute /> },
          { path: "results/:claimId", element: <ClaimDetailRoute /> },
          { path: "report", element: <ReportRoute /> },
          { path: "overlays", element: <OverlaysRoute /> },
        ],
      },
      { path: "/benchmark", element: <BenchmarkRoute /> },
      { path: "/methodology", element: <MethodologyRoute /> },
      { path: "/settings", element: <SettingsRoute /> },
      { path: "*", element: <NotFoundRoute /> },
    ],
  },
]);
