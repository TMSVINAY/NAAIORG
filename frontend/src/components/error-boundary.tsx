import { Component, Fragment, type ErrorInfo, type ReactNode } from "react";

/**
 * Top-level render guard. Catches any exception thrown while rendering the app
 * tree so a single broken view cannot blank the whole console.
 */
export default class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null; resetKey: number }> {
  state: { error: Error | null; resetKey: number } = { error: null, resetKey: 0 };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // Keep the original stack in the console for diagnosis; the fallback stays calm.
    console.error("Unhandled render error:", error, info.componentStack);
  }

  private retry = () => {
    // Bumping the key remounts the subtree so failed components start clean.
    this.setState((prev) => ({ error: null, resetKey: prev.resetKey + 1 }));
  };

  render() {
    const { error, resetKey } = this.state;
    if (!error) return <Fragment key={resetKey}>{this.props.children}</Fragment>;

    return (
      <div className="canvas-grid grid min-h-screen place-items-center bg-paper px-5 py-12">
        <div className="w-full max-w-[560px] border border-line-strong bg-surface">
          <div className="border-b border-line px-5 py-4">
            <div className="eyebrow">Runtime / render error</div>
            <h1 className="serif mt-1.5 text-[30px] leading-none">This view stopped responding</h1>
          </div>
          <div className="space-y-4 px-5 py-4">
            <p className="m-0 text-[12px] leading-relaxed text-muted">
              A component threw while rendering. Your session and the server state are untouched — retrying remounts
              the interface, and reloading rebuilds it from scratch.
            </p>
            <pre className="doc-view m-0 max-h-[180px] text-[11px]">{error.message || "Unknown error"}</pre>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={this.retry}
                className="inline-flex h-8 items-center gap-2 rounded-[3px] border border-signal bg-signal px-3.5 text-[12.5px] font-medium text-white transition-colors hover:bg-[#bf3515]"
              >
                Try again
              </button>
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="inline-flex h-8 items-center gap-2 rounded-[3px] border border-line-strong bg-surface px-3.5 text-[12.5px] font-medium text-ink transition-colors hover:border-ink hover:bg-panel"
              >
                Reload workspace
              </button>
            </div>
          </div>
        </div>
      </div>
    );
  }
}
