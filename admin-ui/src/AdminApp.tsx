import { QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { createQueryClient } from "./api/queryClient";
import { useAdminKeyState } from "./auth/AdminKeyContext";
import { Shell } from "./components/Shell";
import { KeysPage } from "./pages/KeysPage";
import { LoginPage } from "./pages/LoginPage";
import { OverviewPage } from "./pages/OverviewPage";
import { ProvidersPage } from "./pages/ProvidersPage";
import { RefusalsPage } from "./pages/RefusalsPage";
import { RequestsPage } from "./pages/RequestsPage";

function Pages() {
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
          <Route path="refusals" element={<RefusalsPage />} />
          <Route path="providers" element={<ProvidersPage />} />
          <Route path="*" element={<Navigate to="/admin" replace />} />
        </Route>
      </Routes>
    </QueryClientProvider>
  );
}

export function AdminApp() {
  const { adminKey } = useAdminKeyState();
  return adminKey === null ? <LoginPage /> : <Pages />;
}
