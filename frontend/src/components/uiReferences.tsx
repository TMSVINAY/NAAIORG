import { useState } from "react";
import { AlertTriangle, FileImage, Image as ImageIcon, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { Badge, Button, Card, CardHeader, EmptyState, LoadingState } from "./ui";
import { useLive } from "../lib/queries";
import { getProjectUiReferences, projectUiReferenceUrl, rescanProjectUiReferences } from "../lib/api";
import { fmtTime } from "../lib/utils";

/**
 * UI reference panel.
 *
 * Screenshots, mockups and wireframes embedded in requirement documents (or
 * uploaded directly) are mandatory inputs for the UI/UX, frontend and QA
 * agents. This panel makes the preserved originals, the inventory and the
 * image-to-page mapping visible so they cannot be silently ignored.
 */
export function UiReferencePanel({ projectId }: { projectId: string }) {
  const refs = useLive(["project-ui-references", projectId], () => getProjectUiReferences(projectId), 15000);
  const [rescanning, setRescanning] = useState(false);
  const [active, setActive] = useState<string | null>(null);

  const data = (refs.data || {}) as any;
  const images: any[] = data.references || [];
  const inventory = data.inventory || {};
  const mapping = data.mapping || {};

  async function rescan() {
    setRescanning(true);
    try {
      const result: any = await rescanProjectUiReferences(projectId);
      toast.success(`UI reference scan found ${(result?.references || []).length} image(s)`);
      refs.refetch();
    } catch (e: any) {
      toast.error(e.message);
    } finally {
      setRescanning(false);
    }
  }

  const activeImage = images.find((r) => r.path === active) || images[0];

  return (
    <Card>
      <CardHeader
        eyebrow="UI references"
        title={`Reference images (${images.length})`}
        action={
          <Button variant="outline" size="sm" onClick={rescan} disabled={rescanning}>
            <RefreshCw size={13} className={rescanning ? "animate-spin" : undefined} />
            {rescanning ? "Scanning" : "Rescan"}
          </Button>
        }
      />
      <div className="space-y-4 p-4">
        <div className="flex items-start gap-2 border border-line bg-inset px-3 py-2 text-[11px] text-muted">
          <AlertTriangle size={14} className="mt-0.5 shrink-0 text-amber" />
          <span>
            These images are requirements, not decorative attachments. UI/UX, frontend and QA must
            analyse them before implementation and validate the delivered screens against them.
          </span>
        </div>

        {refs.isLoading && !refs.data ? (
          <LoadingState rows={3} label="Loading UI references" />
        ) : images.length === 0 ? (
          <EmptyState
            icon={<FileImage size={15} />}
            title="No UI reference images yet"
            hint="Upload screenshots, mockups or wireframes, or a requirement document with embedded images. They are extracted and preserved automatically."
          />
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {images.map((image) => {
              const url = projectUiReferenceUrl(projectId, image.path);
              return (
                <button
                  key={image.id || image.path}
                  type="button"
                  onClick={() => setActive(image.path)}
                  className={`group flex flex-col overflow-hidden border text-left transition-colors ${
                    activeImage?.path === image.path ? "border-signal" : "border-line hover:border-ink"
                  }`}
                  title={image.path}
                >
                  <span className="flex h-32 items-center justify-center overflow-hidden bg-inset">
                    <img
                      src={url}
                      alt={image.id || image.path}
                      loading="lazy"
                      className="h-full w-full object-contain"
                    />
                  </span>
                  <span className="flex items-center justify-between gap-2 border-t border-line px-2 py-1.5">
                    <span className="flex min-w-0 items-center gap-1.5">
                      <ImageIcon size={12} className="shrink-0 text-faint" />
                      <Badge tone="neutral">{image.id || "ref"}</Badge>
                      <span className="truncate font-mono text-[10px] text-faint">
                        {String(image.path || "").split("/").pop()}
                      </span>
                    </span>
                    <span className="shrink-0 text-[10px] text-faint">{image.origin || ""}</span>
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {activeImage ? (
          <div className="border border-line">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-inset px-3 py-1.5 text-[10.5px] text-faint">
              <span className="truncate font-mono">{activeImage.path}</span>
              <span>
                {activeImage.source ? `from ${activeImage.source}` : ""}
                {activeImage.added_at ? ` · ${fmtTime(activeImage.added_at)}` : ""}
              </span>
            </div>
            <div className="grid place-items-center bg-surface p-3">
              <img
                src={projectUiReferenceUrl(projectId, activeImage.path)}
                alt={activeImage.id || activeImage.path}
                className="max-h-[520px] w-auto max-w-full object-contain"
              />
            </div>
          </div>
        ) : null}

        <details className="border border-line" open={false}>
          <summary className="cursor-pointer select-none px-3 py-2 text-[11.5px] font-medium">
            UI Reference Inventory
            <span className="ml-2 font-mono text-[10px] text-faint">{inventory.path || ""}</span>
          </summary>
          <pre className="max-h-72 overflow-auto border-t border-line bg-surface p-3 text-[10.5px] leading-relaxed text-muted">
            {inventory.content || "Inventory not generated yet."}
          </pre>
        </details>

        <details className="border border-line" open={false}>
          <summary className="cursor-pointer select-none px-3 py-2 text-[11.5px] font-medium">
            Image-to-page mapping
            <span className="ml-2 font-mono text-[10px] text-faint">{mapping.path || ""}</span>
          </summary>
          <pre className="max-h-72 overflow-auto border-t border-line bg-surface p-3 text-[10.5px] leading-relaxed text-muted">
            {mapping.content || "Mapping not generated yet."}
          </pre>
        </details>
      </div>
    </Card>
  );
}
