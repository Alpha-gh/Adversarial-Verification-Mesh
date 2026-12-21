import { createBrowserRouter, Outlet } from "react-router-dom";
import { AppShell } from "./AppShell";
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
      { path: "/jobs/:jobId", element: <JobOverviewRoute /> },
      { path: "/jobs/:jobId/review", element: <ReviewRoute /> },
      { path: "/jobs/:jobId/run", element: <RunRoute /> },
      { path: "/jobs/:jobId/results", element: <ResultsRoute /> },
      { path: "/jobs/:jobId/results/:claimId", element: <ClaimDetailRoute /> },
      { path: "/jobs/:jobId/report", element: <ReportRoute /> },
      { path: "/jobs/:jobId/overlays", element: <OverlaysRoute /> },
      { path: "/benchmark", element: <BenchmarkRoute /> },
      { path: "/methodology", element: <MethodologyRoute /> },
      { path: "/settings", element: <SettingsRoute /> },
      { path: "*", element: <NotFoundRoute /> },
    ],
  },
]);
