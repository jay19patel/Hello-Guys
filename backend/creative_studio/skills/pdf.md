---
name: business-documents
description: Business and technical PDFs: one-pagers and brochures, project proposals, BRD, FRS, project requirements / SRS, and research papers. Use when the reader needs to keep, review, sign off or forward the document.
---
# Business documents

## Choose the structure by document type
- **One-pager / brochure**: 3-7 sections, written for a busy buyer; headings are statements ("Answer every lead in seconds"), a closing CTA.
- **Proposal**: executive summary first (problem, solution, outcome in 4-6 lines); scope with explicit out-of-scope; a timeline table; assumptions; next steps.
- **BRD**: the *why* and *what* of the business, never the *how*. Objectives are measurable; every business requirement has an ID (BR-01), a MoSCoW priority and a rationale.
- **FRS**: the *what the system must do*, module by module (one level-2 section each). Every functional requirement has an ID (FR-01), is testable, and has acceptance criteria written as "Given / When / Then" or a clear pass condition. Separate non-functional requirements (performance, security, availability, usability).
- **Project requirements / SRS**: user stories (As a … I want … so that …), functional and non-functional requirements, milestones, acceptance criteria, out of scope.
- **Research paper / report**: abstract, introduction with a research question, background, methodology, findings (tables for data), discussion, conclusion and recommendations, references.

## Writing rules
- Formal documents: write headings WITHOUT numbers; the renderer numbers them (1, 1.1). Headings are short noun phrases ("Business objectives", "User roles").
- Do not add a "Document information" section: the title page already shows type, version, status, date and authors (put those in `meta`).
- One requirement per row; use "must" for mandatory, "should" for desirable. No vague words ("fast", "user-friendly") without a measure.
- Tables: 2-6 columns, short cells. Use them for requirements, stakeholders, risks, timelines, glossaries and data.
- Bullets start with "- "; max 15 words each.
- Never invent clients, prices, results, statistics or citations. If the brief lacks something, write it as an open question or assumption.
- Research: neutral academic tone; references only from sources the brief gives.

## Visuals (the renderer follows these)
- Formal documents: title page with document info table (type, version, status, date, prepared for/by), a table of contents, numbered headings, header with the document title, "Page X of Y" footer, zebra-striped tables with a brand-colour header row.
- One-pagers: brand-colour cover band with logo, accent bars on headings, a CTA box.
- The user can attach a logo and a picture for any section ("section-N"), placed under that heading.
