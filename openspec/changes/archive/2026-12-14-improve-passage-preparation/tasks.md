## 0. Approvals

- [x] 0.1 Proposal approved 2026-12-13
- [x] 0.2 Specs approved 2026-12-13
- [x] 0.3 Design approved 2026-12-13
- [x] 0.4 Low-level design approved 2026-12-13 (measured figures in the proposal corrected: 661 passages cut short, 3,957 headings under another heading)
- [x] 0.5 PR plan approved 2026-12-13

## 1. Evaluation: passage hits and before/after comparison (PR 1)

- [x] 1.1 `Question.quote` with checks in `load_questions`; `quote_found`; `Outcome.passage_hit` (lld §9)
- [x] 1.2 Report: the "passage hit@10" line, overall and per type; new JSON fields per question and per report
- [x] 1.3 `paired_interval`, `compare_reports` and `--compare-reports BEFORE AFTER`: interval, verdict, won and lost questions, refusals and warnings
- [x] 1.4 README: how to score a change before and after
- [x] 1.5 Unit tests: quotes and whitespace, fixed-seed interval, verdicts, small groups, mismatched and older reports; `db` test: the same quote is a hit on two indexes that split the post differently

## 2. Preparation module and parent headings (PR 2)

- [x] 2.1 `search/prepare.py`: the steps from a cleaned post to its sections move out of `Indexer`, with no change in output (lld §5)
- [x] 2.2 `_SectionBuilder` records `parents`, including headings with no text of their own; `Section.parents` in both models; `Boilerplate.clean` keeps them (lld §2, §5)
- [x] 2.3 Schema: optional `parents`, version stays 2; `run_extract` rewrites a file when headings, levels or parents differ (lld §3)
- [x] 2.4 Tests: parents (empty `h2`, skipped level, back to a higher level), rewritten once and then left alone, fingerprints equal to values frozen from `main`; `db`: an index built by the old code stays fully unchanged

## 3. Skip list and searchable subtitle, both off by default (PR 3)

- [x] 3.1 Settings `search.skip_headings` and `search.index_subtitle`, with checks; `config.example.yaml` and README (lld §4)
- [x] 3.2 Skip sections before merging; the all-matched rule; counts in the index summary (lld §5, §7)
- [x] 3.3 Subtitle in the summary row's `search_heading` and embedding input, in both writers (lld §7)
- [x] 3.4 Fingerprint keys `skipped` and `index_subtitle`, only where they change a post
- [x] 3.5 Tests: whole-heading match, child of a skipped heading, everything matched; `db`: only affected posts re-index, no summary calls, the returned summary text is unchanged

## 4. Heading path, off by default (PR 4)

- [x] 4.1 Setting `search.heading_path`; `Chunk.path`; merged headings kept as lines; `HEADING_PATH_VERSION` (lld §6)
- [x] 4.2 `heading_line`, `fit_path`; the path in the embedding input and `search_heading`; results and the re-ranker keep the short heading (lld §5, §7)
- [x] 4.3 Fingerprint key `heading_path`; the note for post files with no `parents` yet (lld §10)
- [x] 4.4 Tests: today's golden files unchanged with the path off, new golden files with it on, no words lost in merging, over-long paths; `db`: a parent-heading word finds the passage

## 5. Data quality report (PR 5)

- [x] 5.1 `search/quality.py` and `scripts/data_quality.py`: all the counts in lld §8, per source and in total, with `--json`, `--before` and `--skip-headings`
- [x] 5.2 The joined-words detector, independent of the extractor
- [x] 5.3 Tests: one planted defect of each kind is found; no database or network connection is opened; no post text in the output
- [x] 5.4 Check on the real archive (offline, read-only): 312 posts with joined words; 22 headings still missing with the path on, down from 650

## 6. Measure on a copy (no PR; private folder)

Needs PRs 1–5 merged. Each item marked **(ask)** needs the user's yes first.

- [x] 6.1 Back up the live database and restore it as `archive_prep`; the private folder, its config and the guarded `run_step.sh` (lld §11) **(ask)**
- [x] 6.2 Version A: quality report, plus the synthetic and human question sets
- [x] 6.3 Write the targeted questions and controls (Gemini, about $0.15) **(ask)**; the user reviews 20; freeze them; score version A on them
- [x] 6.4 Version B, from the PR 6 branch: dry run, then build (Gemini, about $1.60) **(ask)**; score
- [x] 6.5 Versions C (skip list), D (heading path) and E (subtitle): build and score each; keep or drop each by the rules in lld §12
- [x] 6.6 Results table in this file (numbers only); the user accepts or rejects each step

### Results (2026-12-14)

Measured on a copy of one archive (855 posts). A is the code before this change, B adds words apart, C is B plus the skip list, D is C plus the heading path, E is C plus the searchable subtitle.

| | A | B | C | D | E |
|---|---|---|---|---|---|
| Human recall@10 (36) | 0.854 | 0.854 | 0.854 | 0.868 | 0.854 |
| Human MRR | 0.79 | 0.81 | 0.81 | 0.81 | 0.81 |
| Synthetic recall@10 (191) | 0.833 | 0.827 | 0.827 | 0.843 | 0.838 |
| Synthetic MRR | 0.571 | 0.578 | 0.575 | 0.575 | 0.573 |
| Targeted recall@10 (120) | 0.87 | 0.87 | 0.87 | 0.85 | 0.87 |
| Targeted passage hit@10 | 0.74 | 0.72 | 0.72 | 0.70 | 0.72 |
| Controls recall@10 / passage hit@10 (40) | 0.78 / 0.47 | same | same | same | same |
| p90 seconds, human / synthetic | 7.9 / 8.6 | 7.9 / 7.9 | 7.8 / 7.7 | 7.8 / 7.7 | 7.9 / 7.9 |
| Joined words | 1,621 | 0 | 0 | 0 | 0 |
| Headings missing from passages | 650 | 650 | 649 | 22 | 649 |
| Skip-list sections indexed | 152 | 152 | 0 | 0 | 0 |
| Subtitles not searchable | 767 | 767 | 767 | 767 | 0 |
| Passages | 16,572 | 16,577 | 16,425 | 16,429 | 16,425 |

Every comparison (A to B, B to C, C to D, C to E, A to C) is "no clear change": the text is cleaner, but search is not measurably better or worse.

- **B, words apart: accepted.** Within every limit in lld §12.
- **C, skip list: accepted.** Within every limit.
- **D, heading path: rejected, stays off.** It had to raise targeted passage hit@10; it went from 0.725 to 0.700 (p 0.37).
- **E, searchable subtitle: rejected, stays off.** Synthetic MRR fell 0.2 points, and the rule allowed no fall.

In C, 16 of the 120 targeted questions miss the post, and 17 find the post but not the passage.

## 7. Words stay apart (PR 6: opened early, merged only after 6.6)

- [x] 7.1 `_xml_text`, `_soup_text` and `_code_text` with one rule for both extraction paths (lld §2)
- [x] 7.2 Tests: line breaks, nested lists, paragraphs in a quote, a partly bold word, code; property test that only whitespace changes; the detector from PR 5 fails the old function and passes the new one
- [x] 7.3 Version B's results in the PR body

## 8. Go live (no PR; not on a Saturday)

- [x] 8.1 Back up the live database; copy the new `summary_cache` rows from the copy **(ask)**
- [x] 8.2 The user merges PR 6; `archive extract`; `archive index --dry-run` must show about 312 changed posts and 0 summaries to write, otherwise stop
- [x] 8.3 `archive index` **(ask)**; then add the settings that passed to `config.yaml` and index again
- [x] 8.4 Score the live index once; stop and look if it is more than 1 point from the copy's result
- [ ] 8.5 Drop `archive_prep` when the user says so

Live since 2026-12-14: 315 posts re-indexed for B, then 84 for C; 16,425 passages, 0 summaries written, $0. The live index gives the same result as the copy on every human question (recall@10 0.854, MRR 0.81, p90 7.9 s) and on every count in the data quality report. 8.5 is housekeeping on one machine, so it doesn't hold up archiving the change.

## 9. Record the result (PR 7)

- [x] 9.1 Measurements in the config comments and README. Defaults stay off in the repo, because the results are from one archive
- [x] 9.2 Sync the specs and archive the change

## Every PR (definition of done)

- CI green: `test` (3.11, 3.12), `integration`, `coverage` (≥ 95%, new modules ≥ 95%), `lint`, `safety`
- Tests ship with the code; fixtures are structure-only, with filler text
- With the new settings off, the index is unchanged (PRs 1–5)
- `/code-review high` run; fixes in a separate `Fix review findings on the <area>` commit
- PR template filled; this file's items ticked in the same PR
- Since 2026-12-13 the agent may merge a PR once it is reviewed and CI is green (the user said so after PR 1). PR 6 still waits for 6.6. Nothing is force-pushed or skipped
- No questions, quotes, post text or site-specific headings committed
