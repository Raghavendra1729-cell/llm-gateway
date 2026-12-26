import { QueryClientProvider } from "@tanstack/react-query";
import { Suspense, lazy, useEffect, useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { createQueryClient } from "./api/queryClient";
import { AdminKeyProvider } from "./auth/AdminKeyContext";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { PublicDashboard } from "./pages/PublicDashboard";

// Visitors of the public page do not download the admin pages.
const AdminApp = lazy(() => import("./AdminApp").then((module) => ({ default: module.AdminApp })));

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
    <ErrorBoundary>
      <AdminKeyProvider>
        <Suspense fallback={<p role="status" className="p-6 text-ink-2">Loading</p>}>
          <Routes>
            <Route index element={<Public />} />
            <Route path="admin/*" element={<AdminApp />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Suspense>
      </AdminKeyProvider>
    </ErrorBoundary>
  );
}
