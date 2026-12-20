import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router-dom";
import { Layout } from "../components/Layout";
import { Loading } from "../components/ui";
import { LoginPage } from "../pages/LoginPage";
import { NotFoundPage } from "../pages/NotFoundPage";
import { HomeRedirect, RequireAuth } from "./guards";

// Portal pages are split into their own chunks (charts are only loaded by the admin pages).
const CustomerHomePage = lazy(() => import("../pages/CustomerHomePage"));
const CustomerTicketPage = lazy(() => import("../pages/CustomerTicketPage"));
const AgentQueuePage = lazy(() => import("../pages/AgentQueuePage"));
const TicketWorkspacePage = lazy(() => import("../pages/TicketWorkspacePage"));
const KnowledgePage = lazy(() => import("../pages/KnowledgePage"));
const AdminOverviewPage = lazy(() => import("../pages/AdminOverviewPage"));
const EvaluationPage = lazy(() => import("../pages/EvaluationPage"));
const NotificationsPage = lazy(() => import("../pages/NotificationsPage"));
const SettingsPage = lazy(() => import("../pages/SettingsPage"));

export function AppRoutes() {
  return (
    <Suspense fallback={<Loading />}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/" element={<HomeRedirect />} />
        <Route
          element={
            <RequireAuth>
              <Layout />
            </RequireAuth>
          }
        >
          <Route path="/support" element={<RequireAuth roles={["CUSTOMER"]}><CustomerHomePage /></RequireAuth>} />
          <Route path="/support/tickets/:id" element={<RequireAuth roles={["CUSTOMER"]}><CustomerTicketPage /></RequireAuth>} />
          <Route path="/agent" element={<RequireAuth roles={["AGENT", "ADMIN"]}><AgentQueuePage /></RequireAuth>} />
          <Route path="/tickets/:id" element={<RequireAuth roles={["AGENT", "ADMIN"]}><TicketWorkspacePage /></RequireAuth>} />
          <Route path="/knowledge" element={<RequireAuth roles={["AGENT", "ADMIN"]}><KnowledgePage /></RequireAuth>} />
          <Route path="/admin" element={<RequireAuth roles={["ADMIN"]}><AdminOverviewPage /></RequireAuth>} />
          <Route path="/evaluation" element={<RequireAuth roles={["ADMIN"]}><EvaluationPage /></RequireAuth>} />
          <Route path="/notifications" element={<NotificationsPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </Suspense>
  );
}
