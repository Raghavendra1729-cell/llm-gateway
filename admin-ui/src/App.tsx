import { QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { createQueryClient } from "./api/queryClient";
import { AdminKeyProvider, useAdminKeyState } from "./auth/AdminKeyContext";
import { Shell } from "./components/Shell";
import { KeysPage } from "./pages/KeysPage";
import { LoginPage } from "./pages/LoginPage";
import { OverviewPage } from "./pages/OverviewPage";
import { ProvidersPage } from "./pages/ProvidersPage";
import { PublicDashboard } from "./pages/PublicDashboard";
import { RequestsPage } from "./pages/RequestsPage";

function Authed() {
  const { expire } = useAdminKeyState();
  const [client] = useState(() => createQueryClient(expire));
  useEffect(() => () => void client.cancelQueries(), [client]);
  return (
    <QueryClientProvider client={client}>
      <Routes>
        <Route element={<Shell />}>
          <Route index element={<OverviewPage />} />
          <Route path="keys" element={<KeysPage />} />
          <Route path="requests" element={<RequestsPage />} />
          <Route path="requests/:requestId" element={<RequestsPage />} />
          <Route path="providers" element={<ProvidersPage />} />
          <Route path="*" element={<Navigate to="/admin" replace />} />
        </Route>
      </Routes>
    </QueryClientProvider>
  );
}

// Only /admin/* sits behind the key.
function AdminGate() {
  const { adminKey } = useAdminKeyState();
  return adminKey === null ? <LoginPage /> : <Authed />;
}

// The public page never sees the admin key, and has its own cache.
function Public() {
  const [client] = useState(() => createQueryClient(() => {}));
  useEffect(() => () => void client.cancelQueries(), [client]);
  return (
    <QueryClientProvider client={client}>
      <PublicDashboard />
    </QueryClientProvider>
  );
}

export function App() {
  return (
    <AdminKeyProvider>
      <Routes>
        <Route index element={<Public />} />
        <Route path="admin/*" element={<AdminGate />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AdminKeyProvider>
  );
}
