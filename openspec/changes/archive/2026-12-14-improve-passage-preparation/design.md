## Context

Text reaches the index in five steps: saved page → `extract.py` → post JSON → `boilerplate` and `chunking` → `indexer` (embedding input plus keyword columns). The defects in the proposal come from the first and fourth steps. Facts measured on 13 Dec 2026, read-only, over 855 posts:

- `_xml_text` joins an element's text with nothing between the parts, so a line break or a nested list item vanishes. A prototype that adds a space at those points changed 312 posts (1,643 places) and no character other than whitespace.
- `passages` already has two heading columns: `heading` (shown in results and given to the re-ranker) and `search_heading` (matched by BM25). On summary rows both are empty.
- The weekly run calls `archive run`, which re-extracts every post and updates the live index in place. The quality check runs only on `--swap`.
- `run_extract` rewrites a post file only when its text hash, categories or status change.
- The live index is generation 2, with the local model `qwen3-embedding-0.6b-archive-v5`, keyword weight 0.25 and 100 candidates per list.
- The database is 706 MB, and the disk has 315 GB free.

## Goals / Non-Goals

**Goals:**
- Fix the joined words and lost headings at their source.
- Measure each step on its own, on a copy, before any of it reaches the live index.
- Change nothing for a user who leaves the new settings off, apart from the extraction fix.
- Pay Gemini once for any summary.

**Non-Goals:**
- Retraining the embedding model, or changing passage size, fusion or the re-ranker.
- LLM-written passage context, transcripts and topic tags.
- A general sandbox command. The copy is set up by hand with a config file.

## Decisions

### 1. One block-aware text function
- A single function walks an element and adds a space at block boundaries: line breaks, list items, nested lists, paragraphs, quotes and table cells. Inline tags add nothing, so `re<b>write</b>` stays one word. In code blocks a line break becomes a newline.
- The main path and the HTML fallback both use it. Today the fallback puts a space around every tag, which splits words that are partly bold.
- **Why not swap `<br>` for a space in the HTML first:** that fixes line breaks but not nested lists, and leaves the two paths different.

### 2. Parents are recorded at extraction and used at indexing
- `_SectionBuilder` keeps a stack of open headings, including ones with no text, and stores each section's `parents`.
- `parents` is always written, whatever the settings say. The stored data is then complete, and switching `heading_path` on needs no re-extraction.
- The schema stays at version 2 with `parents` optional. Version 3 would make every existing file invalid until re-extracted, for a field that is safe to be missing.
- The rewrite check also compares headings, levels and parents. The first run rewrites all the post files once. That alone re-indexes nothing, because the fingerprint leaves parents out while `heading_path` is off.

### 3. Heading path: two existing columns, no migration
- `search_heading` holds the folded path ("Running meetings > Agendas"). `heading` keeps "Agendas" for results and the re-ranker.
- The embedding input puts the path on the line where the heading goes today: `{title}\n{path}\n{text}`.
- If the path is too long for the room kept for title and heading (1,000 characters), the outermost headings go first.
- **Merged sections:** the passage keeps the first section's path. Each later section starts with a line holding the part of its own path that the passage doesn't already have. A short "Conclusion" merged into the next chapter therefore doesn't hide that chapter's name. These lines count towards `chunk_words`.
- **Why not put the path in the passage text:** it would show in results and quotes, and push more passages over the re-ranker's limit.

### 4. Skip list: before merging, after summaries
- Order: boilerplate → summary input → skip → merge → split. The summary is written from the full cleaned text, so editing the list never costs a Gemini call.
- Skipping before the merge keeps a short "Timestamps" section from being folded into real content.
- Headings are compared whole, using the same normalisation as the boilerplate filter.
- The starting list for this archive goes in the local `config.yaml`: timestamps, references, sponsor blocks and related-episode lists. "In this episode" stays indexed, because it describes the episode.

### 5. Subtitle: on the summary row
- Keyword: the folded subtitle goes in the summary row's empty `search_heading`. Semantic: the subtitle is added to the summary's embedding input, between the title and the summary.
- One row per post carries it, so a long post doesn't repeat it 30 times. The stored summary text is untouched.
- A post without a summary has no searchable subtitle. Today every post has one.

### 6. Fingerprints change only where the output does
- New keys join the fingerprint only when a setting is on **and** affects that post: it has parents or merged headings, a skipped section, or a subtitle.
- With the settings off, the fingerprint is byte-for-byte what it is today, so merging the code doesn't trigger a mass re-index. A test pins this.
- `CHUNKER_VERSION` isn't bumped, because the output is the same with the settings off. The heading path has its own version number.

### 7. Measure on a copy, using the real commands
- **Copy:** restore a fresh backup into a second database, `archive_prep`. Make a private folder with copies of the post files and manifests, and links to the saved pages, the models and `.env`, so no secret is duplicated. A separate config file there names both.
- The normal `archive extract`, `archive index` and `eval_search.py` then run with `--config`, so the code that is measured is the code that ships.
- **Never fetch from the copy:** only `extract` and `index` are used, never `run`, `discover` or `fetch`.
- **Order:** A → B → C → D → E, each built in place on the one before and scored before moving on. If a step fails, the next one builds on the last version that passed.
- **Two comparisons per step:** against the previous version, to see what the step did, and against A, for the limits. Several small losses can't add up unnoticed.
- **Conditions:** the same posts throughout, nothing else using the GPU, and not during the weekly run. The GPU lock covers one process only, and two at once hung the Mac before.
- **Why not a second generation in the live database:** weekly runs would update the live one with the new code while the test was going on.

### 8. The targeted questions
- About 160, written by Gemini from the **saved page**, not from our extracted text, so the question doesn't inherit the defect. The scripts and questions stay in the private experiment folder.
- **Split:** 90 from passages with a lost or parent heading, 30 from passages with joined words, and 40 controls from posts with neither. Most are about headings because the heading path is the step that has to prove a gain.
- **Each has a quote:** one sentence or less, checked to be on the page. The filters from the November question set apply (no copied text, no title words). You review a sample before the set is frozen.
- With 120 affected questions, a gain of about 6–9 points is reliably detectable, judging by the spread in past runs. A smaller true gain would show as "no clear change", and the heading path would stay off.

### 9. Evaluation code
- **Passage hit@10** uses the results already returned by each search, so it adds no searches.
- **Comparison** reads two saved JSON reports. The interval comes from 10,000 bootstrap resamples of the per-question differences with a fixed seed, so it repeats exactly.
- **Data quality** is a separate offline script that uses the indexer's own preparation functions. It finds joined words independently of the fix: an extracted word that equals two or more neighbouring words on the page run together. A bug in the new function can't hide itself.

### 10. Going live
- The extraction fix has no switch, so its PR stays unmerged until version B passes. The settings' PRs can merge earlier, because they are off.
- Before that merge: back up the live database, then copy the new rows of `summary_cache` from the copy to the live one. The table is keyed by content, so those rows are exact matches. The summaries that ship are then the ones that were measured, and Gemini isn't paid twice.
- Then run `archive extract` and `archive index` by hand rather than leaving it to the weekly job, score the live index once, and switch on the settings that passed.

## Decisions (made with the user)

- Scope, metrics and targets: proposal approved 13 Dec 2026.
- Requirements: specs approved 13 Dec 2026. The path is for search only, the skip list matches whole headings, and the new settings are off by default.

## Risks / Trade-offs

- **The heading path may lower semantic scores.** The model was trained on `{title}\n{heading}\n{text}`. **Mitigation:** it must show a clear gain, and stays off otherwise. A keyword-only path is a cheap fallback to try, as a follow-up.
- **The 2-point limit is tight for 36 questions.** One question lost completely is 2.8 points. **Mitigation:** if only the human set breaks the limit, I bring you the questions that changed and you decide. It is never waved through.
- **Summaries of 312 posts are rewritten in step B,** so B measures cleaner text and new summaries together. **Mitigation:** the report's passages-only scores leave summaries out.
- **Five looks at the same questions** raise the odds of a lucky win. **Mitigation:** only the heading path has to prove a gain, and its test is fixed here in advance: version D against the one before it, passage hit@10 on the 120 affected questions.
- **Speed is already at 7.8–7.9 s against a limit of 8 s.** These changes add no rows to re-rank, but passages with merged headings are slightly longer.
- **Questions written by Gemini** are cleaner than real ones. The 36 human questions stay as the check on that.

## Migration Plan

1. Merge the measurement PRs and the settings PRs. Nothing changes in the live index.
2. Set up the copy and run the baseline. Write and freeze the questions (Gemini, about $0.15, needs your yes).
3. Build and score B (about $1.60 for summaries, needs your yes), then C, D and E. You see the results table.
4. With your yes: back up, copy the summary rows, merge the extraction PR, and run `extract` and `index` on the live archive.
5. Switch on the settings that passed, re-index (free), and score the live index once.
6. Drop the copy when you're happy.

**Undoing it:** turn a setting off and re-index, or revert the extraction PR and restore the backup.

## Open Questions

None.
