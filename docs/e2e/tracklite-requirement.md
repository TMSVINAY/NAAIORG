# Requirement: "TrackLite" — Personal Expense Tracker

Author: CEO (sample intake document for E2E validation)
Date: 2026-11-30

## 1. Background
I currently track expenses in a spreadsheet. I want a small, fast application I can run locally
to record daily expenses, categorise them, and see monthly summaries.

## 2. Scope
Build **TrackLite** as a local-first application. It must be usable by a single user on one
machine. No cloud deployment, no user accounts, no mobile app in v1.

## 3. Functional requirements
- FR1: Add an expense with amount, date, category, and an optional note.
- FR2: List expenses with filtering by date range and category.
- FR3: Edit and delete existing expenses.
- FR4: Show a monthly summary: total spent, count of expenses, and breakdown by category.
- FR5: Export the current filter view to CSV.
- FR6: Categories are predefined (food, transport, housing, entertainment, other) — the user
  may also create custom categories.

## 4. Non-functional requirements
- NFR1: All data must persist locally between runs.
- NFR2: The application must start in under 2 seconds on a normal laptop.
- NFR3: Input validation must reject negative amounts and invalid dates with a clear message.
- NFR4: The code must include automated tests for the core logic.

## 5. Technology preferences (open — propose in architecture)
- The CEO has no strong preference. A Python solution is acceptable. If a small web UI is
  easier to use than a CLI, propose it in the architecture phase.

## 6. Open questions for the CEO (the organisation may need to clarify)
- Q?: Should the CSV export include the category breakdown, or just the raw rows?
- Q?: Is a CLI sufficient for v1, or is a browser UI required?

## 7. Out of scope
- Multi-user support, cloud sync, mobile apps, budgeting advice/ML features.
