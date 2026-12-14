# Argo Intelligence Hub — MECE Protocol

Local-first intelligence tracking archived under `$ARGO_STATE_DIR/intel/reports/` (Markdown vault, searchable via `argo local-search`, zero external platform lock-in). Available visually in the DSH Workbench Intelligence Hub and via CLI/Agent workflows:

1. **Topic Tracking (Incremental Diff)**:
   - Run `argo search "<topic>" --intent news --verify 3 --yaml` (or `argo watch`).
   - Normalize and deduplicate URLs against prior runs so only verified new developments are highlighted; preserve `[N]` citations and support one-click retry on failed/pending topics.
2. **Daily Digest**:
   - Aggregate active topic briefs using a customizable digest prompt into one structured executive summary (3–5 key takeaways, per-topic delta, 2 high-signal follow-ups), archived to `reports/digests/<id>.md`.
3. **Company Dossier (Full-Profile Vault)**:
   - Build and incrementally update per-company dossiers across 4 MECE dimensions: product & tech, monetization & pricing, ecosystem & customers, funding/financials & risks.
   - Archive to `reports/companies/<slug>.md` with a verified source ledger; explicitly mark uncovered dimensions as unverified rather than fabricating.
4. **Peer Comparison**:
   - Require `>= 2` archived companies; synthesize a side-by-side Markdown comparison matrix across chosen dimensions, flag evidence gaps, archive to `reports/comparisons/<id>.md`, and hand off to a DSH native session for deep-dive actions.
