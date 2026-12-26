import { Component, type ReactNode } from "react";
import { Button } from "./Button";

type Props = { children: ReactNode };

/** Also catches a page file that is gone because a new version was deployed. */
export class ErrorBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <main className="mx-auto max-w-md space-y-4 px-4 py-24">
        <h1 className="text-lg font-semibold">This page stopped working</h1>
        <p className="text-md text-ink-2">The gateway itself is not affected. Reload to get the current version of the page.</p>
        <Button onClick={() => window.location.reload()}>Reload the page</Button>
      </main>
    );
  }
}
