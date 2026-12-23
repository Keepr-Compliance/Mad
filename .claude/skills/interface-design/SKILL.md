---
name: interface-design
description: Load before designing or building any new portal interface (page, toolbar, list, form, dialog) in admin-portal or broker-portal — shared component inventory, narrow and wide layout rules, and pre-PR checks.
---

# Interface Design (portals)

Use this before you plan, build or review new UI in `admin-portal/` or `broker-portal/`.
Measured at `develop` @ `df779214b`. Re-check paths if HEAD has moved far.

Why it exists: a new admin list page shipped with its desktop controls stacked on narrow screens and its card list capped at a fixed pixel width, while a phone kit for exactly that page shape already existed.

---

## Step 0: Inventory before you build (MANDATORY)

1. Read the two package docs: `packages/design-system/DESIGN-SYSTEM.md` (tokens, recipes, section "Phone") and `packages/ui/README.md` (kit APIs, Report kit, Dropdown).
2. Open `.claude/skills/interface-design/components.md`. For every control on your page, find the row and the reference implementation. Open that file and match it.
3. Check the portal-local shared dirs too: `broker-portal/components/ui/`, `admin-portal/components/shared/`, `admin-portal/components/layout/`, `broker-portal/components/layout/`.
4. List what the page shell already shows for empty, loading, error and offline states. Reuse it; do not add a second notice.
5. Write the result in the plan: each control → component → reference file. A control with no row needs a written reason why the shared one cannot do the job (see House rules).

### Where shared UI lives

| Package | Role | Path |
|---|---|---|
| `@keepr/design-system` | Tokens + dependency-free primitives (Button, Card, Badge, Table, Modal, PageHeader, Input/SearchInput, EmptyState, Spinner) | `packages/design-system/src/` |
| `@keepr/ui` | Radix-based kit: dialogs, Dropdown, phone kit (`src/components/phone/`), report kit (`src/components/report/`), saved views, sharing, charts | `packages/ui/src/` |

Both portals depend on them as `file:../packages/...` (`admin-portal/package.json`, `broker-portal/package.json`) and list them in `transpilePackages` (`*/next.config.mjs`). Real import lines:

```tsx
import { PageHeader } from '@keepr/design-system';                    // admin-portal/app/dashboard/organizations/page.tsx
import { SegmentedTabs } from '@keepr/ui';                             // admin-portal/app/dashboard/reports/ReportsIndex.tsx
import { BottomSheet, PhoneClearFilters, PhoneFilterBar, PhoneResultsRow, PhoneSortButton, SearchField } from '@keepr/ui';
                                                                       // broker-portal/components/submission/SubmissionFilters.tsx
import ListFilterCard from '@/components/ui/ListFilterCard';           // same file, broker-local
```

---

## Narrow widths (below 768px)

**Breakpoint: `md` = 768px.** Evidence:
- `DESIGN-SYSTEM.md` "Phone": "Everything here applies below `md` (768px)".
- No `screens` override in `admin-portal/tailwind.config.ts`, `broker-portal/tailwind.config.ts` or either preset, so Tailwind's default `md` (768px) applies.
- Media queries in code use the same edge: `'(max-width: 767px)'` (`broker-portal/components/users/UserListClient.tsx`, `broker-portal/components/settings/PeopleCard.tsx`), `'(min-width: 768px)'` (`admin-portal/components/layout/Sidebar.tsx`, kit `Drawer`).

**Show/hide pattern (CSS first).**

| Block | Class | Example |
|---|---|---|
| Phone only | `md:hidden` | `PhoneFilterBar className="md:hidden"` in `SubmissionFilters.tsx`; card list `flex flex-col gap-2 md:hidden` in `broker-portal/app/dashboard/submissions/page.tsx` |
| Desktop only | `max-md:hidden` (most used); `hidden md:flex` also occurs | table `max-md:hidden` in the same page; `UserListClient.tsx` |

Counts (`git grep -o -E "[\"' \`]<class>" -- <portal> ':!*.test.*' ':!**/__tests__/**' | wc -l`): broker `md:hidden` 9, `max-md:hidden` 13, `hidden md:{block,flex,grid,table}` 2; admin 2 / 2 / 1.

**Use `matchMedia` only when a prop or behaviour must change, not to hide a block.** In the repo: `UserListClient.tsx` forces the card view below md; `PeopleCard.tsx` sets `pickerPresentation` to `sheet`; kit `Drawer` closes when crossing to md. Broker has `broker-portal/hooks/useMediaQuery.ts`; it returns `false` on the server, on first render and in jsdom, so the desktop branch renders first. Admin has no such hook.

**Rules**
1. Do not stack desktop controls on a phone. Below md, render the phone kit and hide the desktop bar.
2. Standard phone list toolbar = one search row + filter buttons + one bottom sheet per filter + results row. Use `PhoneFilterBar` (`packages/ui/src/components/phone/filter-bar.tsx`). Reference pages: `broker-portal/components/submission/SubmissionFilters.tsx` and `broker-portal/components/users/UserPhoneFilters.tsx`.
3. `PhoneFilterBar` takes **exactly two** filters (`filters: readonly [PhoneFilterSpec, PhoneFilterSpec]`) plus an optional `trailing` square control (`PhoneSortButton`). More filters: say so in the plan and pick `FilterButton` (one icon opening a sheet) or extend the kit; do not hand-build a third column.
4. Touch targets ≥44px (`min-h-11`); text inputs 16px below md; hover only behind `[@media(hover:hover)]:` (DESIGN-SYSTEM.md "Phone").
5. Phone lists: one card per row, the whole card one link (`ListCard` contract). Pair `PageHeader phoneHideTitle` with `MobileTopBar title`.
6. Both blocks read the SAME state (filters, search, sort, URL). Do not fork state per width. `UserPhoneFilters.tsx`: "State stays in UserListClient; this only presents it."

---

## Wide widths

1. Page container: pages sit inside `max-w-7xl mx-auto` (49 page files; `git grep -l "max-w-7xl mx-auto" -- 'admin-portal/app/**/*.tsx' 'broker-portal/app/**/*.tsx' | wc -l`), detail pages `max-w-5xl mx-auto`. The shell adds `p-4 md:p-6` (`admin-portal/app/dashboard/layout.tsx`, `broker-portal/components/layout/DashboardShell.tsx`).
2. Lists, tables and card grids fill that container (`w-full` / `min-w-full`). Do not add a narrower fixed cap (`max-w-[NNNpx]`, `max-w-2xl`) on a list.
3. Cap line length of prose only, on the `<p>`: `mx-auto max-w-xl` under a full-width table in `admin-portal/app/dashboard/reports/submissions/SubmissionTable.tsx` and `admin-portal/app/dashboard/reports/user-activity/UserActivityTable.tsx`.

---

## House rules

| Rule | Source |
|---|---|
| Match the reference implementation exactly; do not substitute icons, layout or spacing without asking | `CLAUDE.md` "UI Development" |
| No button may blend into its background: no ghost/transparent button on a tinted panel, confirm bar or dialog; use `secondary` | `packages/ui/README.md` "Design rules" 1 |
| Button labels on one line; stack full-width if they do not fit | `packages/ui/README.md` "Design rules" 2; DESIGN-SYSTEM.md "Core conventions" |
| New UI uses the primitives; do not hand-roll button/card/badge/input styles | DESIGN-SYSTEM.md "Adoption status & migration" |
| A NEW control or notice needs a written reason (in the plan and PR) why the shared one cannot do it | this skill (no earlier in-repo source) |
| UI copy short: banners and notices about 3–4 short sentences (what happened, what still works, the one action); long lists get Show more | this skill (no earlier in-repo source) |
| Hand-written form controls set `text-gray-900 bg-white` (the DS `Input` already does) | this skill; see `packages/design-system/src/components/Input.tsx` |
| Build a reusable pattern as a shared component; reuse before you build | this skill (no earlier in-repo source) |

---

## Engineer pre-PR checklist

- [ ] Step 0 inventory written in the plan: control → component → reference file; reasons for any new control
- [ ] Narrow checked in a browser below 768px (e.g. 375px): no stacked desktop controls, phone kit shown, nothing overflows
- [ ] Wide checked at ≥1440px: lists fill the container, only prose is capped
- [ ] Narrow and wide blocks share one state source; switching width keeps filters
- [ ] Tests assert the wrapper classes (`md:hidden` / `max-md:hidden`) and that each block renders the same data
- [ ] Every button visible against its surface; copy short

## Reviewer checklist

- [ ] Plan/PR lists the inventory; every new control has a written reason
- [ ] Open the reference implementation and compare
- [ ] Below md: phone kit used, desktop bar hidden by class, no fixed widths that overflow
- [ ] Wide: no fixed cap on list/card containers
- [ ] No duplicate of a shell element (empty/loading/error/offline notice)

---

## Known limits

1. jsdom has no media queries and no `matchMedia` by default. Tests can only assert classes; both the `md:hidden` and `max-md:hidden` blocks are in the DOM at once. Examples: `broker-portal/__tests__/phone-title-3896/phone-title.test.tsx`, `broker-portal/__tests__/submission-row-b-3904/list.test.tsx`.
2. `useMediaQuery` returns `false` in jsdom, so tests see the desktop branch unless they stub `matchMedia`.
3. Real widths need a look in a browser (dev tools device mode or a resized window). A green test run does not show overflow or stacking.
