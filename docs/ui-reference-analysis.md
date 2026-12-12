# UI Image Reference Analysis (mandatory policy)

Requirement documents frequently carry **screenshots, UI mockups, wireframes,
diagrams and design-reference images**. In this organisation those images are
treated as **requirements**, never as decorative attachments. This document
describes the enforced policy and the deliverables agents must produce before
any UI implementation starts.

## What the system does automatically

The intake pipeline (`backend/app/intake/ui_references.py`) makes it impossible
to silently lose a reference image:

1. **Direct image uploads** (`png`, `jpg`, `jpeg`, `gif`, `webp`, `bmp`, `svg`,
   `tif`, `tiff`, `ico`) are preserved under
   `requirements/images/uploads/`.
2. **Images embedded in DOCX** (`word/media/*`) and **PDF** documents are
   extracted under `requirements/images/<document-stem>/`.
3. Original files are **never overwritten** — a numeric suffix is added on name
   collisions, so the preserved references stay byte-identical to the source.
4. Every image is recorded in `requirements/images/references.json` with a
   stable `R-NN` id, origin, source document and byte size.
5. Two agent-facing documents are generated/maintained:
   - `requirements/ui-reference-inventory.md` — regenerated inventory of every
     reference image with the required analysis checklist.
   - `requirements/ui-reference-map.md` — the image-to-page mapping template.
     It is created once and **only appended** for genuinely new images, so
     completed mapping work is never overwritten.
6. An activity event `ui.references.detected` is emitted on upload and
   `ui.references.rescanned` on rescan.

The Files tab of a project shows a **UI references** panel with thumbnails, a
rescan button, and the generated inventory / mapping. Endpoints:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/projects/{id}/ui-references` | references + inventory + mapping payload |
| `POST` | `/api/projects/{id}/ui-references/rescan` | rescan workspace and refresh the manifest/inventory |
| `GET` | `/api/projects/{id}/ui-reference-file?path=` | serve a preserved image (validated to `requirements/`) |

## Mandatory agent behaviour

Whenever reference images exist, **every task packet** carries a
`UI REFERENCE IMAGES (MANDATORY…)` section listing the images and the required
roles/deliverables. Each generated agent workspace (`AGENTS.md`) also states the
policy. The relevant catalog roles were extended accordingly.

### UI/UX Architect (`ui-ux-architect`)
1. Inspect **every** embedded image.
2. Identify the page layout and component hierarchy.
3. Analyse navigation, sidebar, header, cards, tables, forms and buttons.
4. Identify colours, typography, spacing, alignment and visual styles.
5. Identify responsive design behaviour where references are available.
6. Identify visible interactions and expected user journeys.
7. Create a page-by-page design specification.

### Frontend Developer (`frontend-developer`)
1. Read the UI/UX specifications.
2. Use the original images as visual references.
3. Reproduce the intended layout and visual appearance.
4. Implement functional interactions.
5. Maintain consistency across all pages.
6. Validate the implementation against the original reference images.

### QA (`qa-manager`, `functional-tester`, `ui-automation-tester`)
1. Compare implemented screens against the reference images.
2. Identify visual deviations.
3. Check missing components and interactions.
4. Validate responsive behaviour.
5. Report discrepancies with screenshots.

## Mandatory rules

- Never ignore embedded UI images.
- Never treat reference images as decorative attachments.
- Never replace detailed references with generic dashboard templates.
- Do not invent major UI components that contradict the references.
- Where images and written requirements conflict, identify the conflict and
  resolve it using documented requirements or an explicit, recorded assumption.
- Maintain a mapping between each reference image and its application page.
- Preserve the original reference images throughout development.

## Required deliverables (before frontend implementation)

1. **UI Reference Inventory** — `requirements/ui-reference-inventory.md`.
2. **Image-to-Page Mapping** — `requirements/ui-reference-map.md` (completed).
3. **Page Structure Specification** — `design/`.
4. **Component Inventory** — `design/`.
5. **Design System Specification** — `design/`.
6. **Interaction Specification** — `design/`.
7. **Responsive Behaviour Specification** — `design/`.

## Completion definition

Final implementation must be **visually compared** against the supplied
references. A page is **not** complete because it renders successfully: it must
satisfy both the functional requirements and the visual reference requirements.
QA may not approve a page that renders but does not match the references.
