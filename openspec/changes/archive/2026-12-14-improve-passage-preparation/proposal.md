## Why

Some of the text search indexes is damaged or missing its context before any search runs. Measured on 13 Dec 2026 over all 855 posts:

- **Joined words:** 312 posts have words run together where the page had a line break or a nested list ("end of sentence.Next", "Parent itemChild one"), 1,643 places in all. Joined sentences also hide the sentence boundary from the splitter.
- **Lost headings:** 764 headings never reach the index. 301 have no text directly under them (an `h2` followed at once by an `h3`), and 463 disappear when a section under 40 words is merged into the next.
- **No parent heading:** 3,957 of 9,630 headings (in 431 posts) sit under another heading, and their passages don't say which one.
- **Not content:** 264 passages in 84 posts are timestamps, references, sponsor blocks or lists of other episodes.
- **Unsearched subtitles:** 767 posts have a subtitle. It is stored but never searched.

Paraphrased questions are the weakest type that this could help: recall@10 is 0.76 on the human set, below the project's own 0.8 rule for giving passages more context. This change does that for free, using the post's own headings, before any paid LLM-written context is considered.

## What Changes

- **Extraction keeps words apart.** Line breaks and nested list items become separate words. Only whitespace changes: a prototype run over all 855 posts changed no other character.
- **Passages know where they sit.** Each passage carries its heading path ("Parent > Child"), used by keyword and semantic search. A heading with no text of its own is kept in the path of the sections under it, and a heading merged away stays in the passage text.
- **Non-content sections are skipped.** Sections whose heading is on a list in the local `config.yaml` are not indexed. The list is empty by default, and the repo holds no site text.
- **Subtitles become searchable** through the post's summary row, so they aren't repeated in every passage.
- **Off until measured.** The heading path, skip list and subtitle are settings that default to today's behaviour. Each is switched on only if it passes the checks below.
- **The evaluation can judge this kind of change:** data-quality counts, a passage-level score, a before/after comparison with confidence intervals, and a targeted question set.

## How we'll know it worked

Recall on the existing questions can't prove this change on its own. In past before/after runs, the smallest change the sets could reliably detect (80% power) was mostly 4–8 points on the 191 synthetic questions and 6–11 on the 36 human ones. A clean-up may be worth less than that. So there are four checks.

**1. Data quality: did we fix the defect?** Exact counts over the whole archive, free to run.

| Metric | Before | Target |
|---|---|---|
| Posts with joined words | 312 | 0 |
| Headings missing from the index | 764 | 22 or fewer, apart from skipped sections: those have no text under them, or the extractor drops them |
| Headings under another heading whose passages don't name it | 3,957 | 0, apart from skipped sections |
| Non-content passages | 264 | 0 |
| Posts with a subtitle that search can't see | 767 | 0 |
| Posts where extraction changed anything but whitespace | n/a | 0 |
| Passages cut short by the re-ranker's 512-token limit | 661 (usually by about 16 tokens) | no increase |

**2. Targeted questions: does it help where the data was broken?** About 120 new questions written from affected passages, plus 40 from unaffected posts as a control. They are written and frozen before any fix is measured. Each stores a short quote that answers it.

- **Main metric, passage hit@10:** the share of questions where a returned passage contains that quote (ignoring whitespace). It matches on text, because passage ids change when posts are re-split.
- **Also reported:** post recall@10 and MRR.
- **Target:** passage hit@10 goes up, with the 95% interval of the paired difference above zero and a p-value below 0.05. The control questions shouldn't move.

**3. Existing questions: did we break anything?** Last measured 20 Nov on 839 posts with the settings now live. The baseline is re-run on today's posts first.

| Metric (returned results) | 191 synthetic | 36 human |
|---|---|---|
| Recall@10 | 0.83 | 0.85 |
| MRR | 0.58 | 0.80 |
| Recall@10, paraphrased questions | 0.83 | 0.76 |

- **Limit:** recall@10 falls by no more than 2 points on either set, the same margin as the swap check. MRR falls by no more than 3 points on the synthetic set.
- **Reported, not a limit:** recall by question type, recall at the semantic stage, and the questions won and lost. The human set is too small to decide on alone.

**4. Cost and speed.** p90 search time stays within the 8 s target (7.8–7.9 s now).

**One step at a time.** Each version adds one thing to the one before, and all of them run on the same posts, questions, model and search settings, in a copy of the database:

| Version | Adds | Switched on if |
|---|---|---|
| A | nothing (baseline) | |
| B | extraction fix | checks 1, 3 and 4 pass |
| C | skip list | checks 1, 3 and 4 pass |
| D | heading path | all four checks pass |
| E | subtitle | checks 1, 3 and 4 pass, and synthetic recall@10 or MRR doesn't fall |

B and C repair plain defects, so they only have to do no harm. D has to prove a gain, because it changes the text format the local embedding model was trained on and could lower its scores. If D fails, it stays off, and retraining or LLM-written context becomes a separate proposal.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `content-extraction`: line breaks and nested list items keep words apart; sections keep their parent headings, including those with no text of their own.
- `post-storage`: the post JSON records each section's parent headings.
- `search-indexing`: passages carry a heading path, merged headings are kept, configured sections are skipped, and the subtitle is searchable. These settings are part of change detection.
- `hybrid-search`: the search quality evaluation gains the data-quality counts, passage hit@10 and the paired before/after comparison.
- `archive-cli`: the new `search` settings.

## Impact

- **Code:** `extract.py`, `search/chunking.py`, `search/embeddings.py` (passage text), `search/indexer.py`, `search/fingerprint.py`, `config.py`, `search/evaluate.py`, `scripts/eval_search.py`.
- **Goes live without a check unless we plan for it:** the weekly run re-extracts every post and updates the live index in place, and the quality check only runs on a swap. So version B is measured on the copy before its PR is merged, the database is backed up first, and the extraction PR is merged only after the result is accepted.
- **Undoing it:** C, D and E are undone by changing the setting and re-indexing. B is undone by reverting the PR or restoring the backup.
- **Newsletter sites:** no requests. Everything is rebuilt from the saved pages.
- **Gemini cost, needs a yes each time:** about $1.60 to rewrite the 312 changed posts' summaries (estimated from the last weekly run; the dry run gives the real figure), and about $0.15 for the new questions (the last 191 cost $0.17). Embedding is local and free.
- **Private data:** the new questions and quotes come from paid posts, so they stay in the data folder, never in the repo.
- **Time:** a full local re-embed takes about 35–45 minutes on this Mac.
- **Out of scope:** podcast transcripts, topic tags for posts without categories, token-based splitting, LLM-written passage context, and retraining the embedding model.
