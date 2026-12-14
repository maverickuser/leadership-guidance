# hybrid-search Specification

## Purpose
Searching the archive by keywords and by meaning together, combining the results, re-ranking them and returning passages and post summaries with their sources.
## Requirements
### Requirement: Hybrid retrieval
For each query the system SHALL run BM25 keyword search and semantic search over all passages and post summaries, take the top `search.candidates` (default 100) from each, and combine them into one candidate list with reciprocal-rank fusion weighted by `search.fusion_weights` (default keyword 0.25, semantic 2.0), so that passages found by both methods rank above passages found by only one at similar positions. Combining SHALL be deterministic: the same query against the same store always gives the same order.

#### Scenario: Semantic match without shared words
- **WHEN** the query is "how to handle an underperforming engineer" and a post discusses "coaching a struggling team member" without those words
- **THEN** that post's passage is among the candidates

#### Scenario: Exact term match
- **WHEN** the query is "bar raiser"
- **THEN** passages containing the exact phrase are among the candidates even if their meaning vectors are not the closest

#### Scenario: Keyword matches do not crowd out meaning matches
- **WHEN** a post matches the query's meaning at semantic rank 8 and ten other passages share common words with the query
- **THEN** that post stays among the first 10 posts of the combined list

### Requirement: Safe keyword queries
Any query text SHALL be accepted for keyword search without causing a query-syntax error: punctuation and search-operator words SHALL be treated as ordinary text, and text in double quotes SHALL be matched as a phrase.

#### Scenario: Punctuation and operators
- **WHEN** the query is `what's "bar raiser" AND (hiring)?`
- **THEN** the search runs without error, matching the phrase "bar raiser" and the word "hiring" ("what's" splits into stop-word fragments, as the index splits it)

### Requirement: Re-ranking
The combined candidates SHALL be grouped by post before re-ranking, and each post SHALL get a score from its candidates' fused scores. The re-ranker SHALL score the best passages of the best-scoring posts: up to `search.rerank_posts` posts, and up to `search.rerank_rows_per_post` passages from each (plus the post's summary when the search includes summaries), so that the re-ranker sees many posts rather than many passages of a few posts. Candidates of posts that are not kept SHALL NOT be returned when results are re-ranked. Results SHALL be ordered by the re-ranker's score. If the re-ranker is unavailable, the system SHALL return the kept posts' candidates in combined order and mark the response as not re-ranked.

#### Scenario: Re-ranker reorders
- **WHEN** the combined list puts a loosely related passage first and a directly relevant one fifth
- **THEN** after re-ranking the directly relevant passage ranks above the loosely related one

#### Scenario: Re-ranker unavailable
- **WHEN** the re-ranker fails
- **THEN** results are returned in combined order with `reranked: false`

#### Scenario: One post with many matching passages
- **WHEN** one post's passages fill the first 20 places of the combined list and 9 other relevant posts follow with 1 to 3 passages each
- **THEN** the re-ranker scores passages from all 10 posts, and at most `search.rerank_rows_per_post` passages from the first post

#### Scenario: Relevant posts further down
- **WHEN** a relevant post's best passage is at place 40 of the combined list, and its post is among the `search.rerank_posts` best-scoring posts
- **THEN** that passage is re-ranked and can be returned

### Requirement: Filters
Search SHALL accept these optional filters:
- `source`: one or more source ids, exact.
- `category`: one or more category names, case-insensitive.
- `since` and `until`: ISO dates, inclusive.
- `kind`: `all` (the default), `passages` or `summaries`.

Filters SHALL be applied before results are limited, so up to the requested number of matching results is still returned. An unknown source, unknown category or invalid date SHALL be rejected with an error that lists the valid sources, the valid categories, or the expected date format.

#### Scenario: Source filter
- **WHEN** a search uses `source: ["pragmatic-engineer"]`
- **THEN** every result belongs to a post from that source

#### Scenario: Category filter
- **WHEN** a search uses `category: ["Leadership"]`
- **THEN** every result belongs to a post with the category "Leadership"

#### Scenario: Summaries only
- **WHEN** a search uses `kind: "summaries"`
- **THEN** every result is a post summary

#### Scenario: Unknown category
- **WHEN** a search uses a category that does not exist
- **THEN** it is rejected with an error listing the valid categories

#### Scenario: Unknown source
- **WHEN** a search uses a source id that is not in the store
- **THEN** it is rejected with an error listing the valid source ids

### Requirement: Result content
Each result SHALL contain: rank, relevance score, kind (`passage` or `summary`), id, text, section heading (null for summaries), post id, source, post title, post URL, published date, categories, and which methods found it (`keyword`, `semantic` or both). The number of results SHALL default to 10 and be capped at 30. Results SHALL be chosen across posts: each post's best result first, in score order, then further results from the same posts while slots remain. Results SHALL include at most 3 passages and 1 summary from the same post, so one long post does not crowd out others. When fewer posts are relevant than the number of results asked for, the remaining slots SHALL be filled with further passages of those posts rather than left empty. Without a `source` filter, results SHALL be ranked by relevance across all sources, and every source that has a relevant match SHALL appear in the results (see "Every source represented").

#### Scenario: Broad question
- **WHEN** the query is "recurring advice on hiring across posts" and 10 posts are about hiring
- **THEN** results include summaries of several of those posts, each marked `kind: "summary"` with its post URL and source

#### Scenario: Diverse results
- **WHEN** 6 of the top 10 re-ranked passages come from the same post
- **THEN** only its best 3 are returned and the remaining slots go to other posts

#### Scenario: Ten relevant posts
- **WHEN** a search with `limit: 10` has 10 or more relevant posts among the re-ranked candidates
- **THEN** the 10 results come from 10 different posts, each post's best result, in score order

#### Scenario: Few relevant posts
- **WHEN** a search with `limit: 10` re-ranks candidates from only 3 posts
- **THEN** it returns up to 3 passages and 1 summary from each, in score order, so up to 10 results from 3 posts

### Requirement: Empty and missing cases
An empty or whitespace-only query SHALL be rejected. A query with no matches SHALL return an empty result list, not an error. If no store exists yet, search SHALL return an error telling the user to run `archive index`.

#### Scenario: No store yet
- **WHEN** a search runs before any `archive index`
- **THEN** it returns an error saying to run `archive index`

### Requirement: Search quality evaluation
The project SHALL include a script that reads a local, git-ignored file of test questions, each tagged with a type (`local`, `intent`, `global` or `multi-hop`) and its expected post ids, and reports post-level recall@10 and mean reciprocal rank for keyword only, semantic only, combined, and combined with re-ranking, each with and without summaries and broken down by question type, so model and ranking choices can be compared on the user's own data. A question MAY also hold a `quote`: a short piece of a post that answers it. For questions with a quote the report SHALL give passage hit@10: the share where a passage of an expected post, among the first 10 returned results, contains the quote, comparing text with all whitespace removed. The report SHALL also give the median number of distinct posts in the returned results and the share of expected posts that were in the combined top 10 posts but were not re-ranked.

#### Scenario: Compare stages
- **WHEN** the user runs the evaluation script with 20 test questions
- **THEN** it prints recall@10 and MRR for each of the four stages, with and without summaries, overall and per question type

#### Scenario: Breadth of results
- **WHEN** the evaluation finishes
- **THEN** the report shows the median distinct posts returned per question and the share of expected posts the combined stage found but the re-ranker never scored

#### Scenario: Passage hit across two splits
- **WHEN** the same question is scored on two indexes that split a post differently, and each returns a passage holding the quote
- **THEN** both score a hit, whatever the passage ids

#### Scenario: Right post, wrong passage
- **WHEN** the expected post is returned but none of its returned passages holds the quote
- **THEN** recall@10 counts the post as found and passage hit@10 scores a miss, even if another post's passage holds the quote

### Requirement: Every source represented
When a search has no `source` filter, more than one source is indexed, and results are re-ranked, results SHALL be ranked by relevance across all sources. Each source's best result SHALL be included when its re-ranker score is at least `search.source_min_score`; a source with no post among those kept for re-ranking SHALL have its best-scoring post re-ranked as well, so it can qualify. If a source's best qualifying result would fall outside the requested `limit`, it SHALL take the place of the lowest-ranked result from a source with more than one result, so one source cannot crowd another out. A source with no qualifying result SHALL NOT be forced in. When results are not re-ranked, this rule SHALL NOT apply, because fused ranks do not say whether a result is relevant.

#### Scenario: Both newsletters relevant
- **WHEN** a search for "on-call rotations" finds 15 strong matches in The Pragmatic Engineer and 2 relevant matches in the `scarletink` newsletter, with `limit: 10`
- **THEN** the 10 results include at least the `scarletink` newsletter's best match, and the rest are the best Pragmatic Engineer matches in relevance order

#### Scenario: Only one newsletter relevant
- **WHEN** a search for "Substack podcast transcript" has relevant matches only in The Pragmatic Engineer
- **THEN** all results come from The Pragmatic Engineer, and no weak `scarletink` result is added

#### Scenario: Filtered search
- **WHEN** a search uses `source: ["scarletink"]`
- **THEN** only results from `scarletink` are returned, and the representation rule does not apply

#### Scenario: Not re-ranked
- **WHEN** the re-ranker is unavailable for a search over both newsletters
- **THEN** results keep their combined order and no result is swapped in for representation

### Requirement: Before and after comparison
The evaluation script SHALL compare two saved reports question by question, without running any search or calling Gemini. For recall@10, reciprocal rank and passage hit@10 of the returned results it SHALL print both means, the mean difference, a 95% interval for the paired difference (bootstrap over questions with a fixed seed), and the questions won and lost, overall and per question type. It SHALL say "no clear change" when the interval includes zero, or when a sign-flip test on the paired differences gives a p-value of 0.05 or more. It SHALL refuse reports whose questions differ, and SHALL warn when they differ in number of posts, embedding model or search settings. Each saved report SHALL hold what this needs.

#### Scenario: Clear gain
- **WHEN** the second report's passage hit@10 is higher and the interval for the difference is above zero
- **THEN** the output gives the gain with its interval and lists the questions won and lost

#### Scenario: Too close to call
- **WHEN** recall@10 rises by 1 point and the interval runs from -2 to +4 points
- **THEN** the output says there is no clear change

#### Scenario: Only a few questions changed
- **WHEN** 4 of 120 questions improve, none get worse, and the bootstrap interval is just above zero
- **THEN** the output says there is no clear change

#### Scenario: Different questions
- **WHEN** the two reports were run on different question files
- **THEN** the script stops and says the reports can't be compared

### Requirement: Data quality report
The project SHALL include an offline, read-only report on the prepared text, so a change to extraction or splitting can be checked by exact counts. It SHALL give, per source and in total:
- posts with joined words and the number of places, found by comparing extracted words with the saved page;
- headings on the page that reach neither a passage's heading, its path nor its text, leaving out skipped sections and headings whose whole text was removed as boilerplate;
- passages from sections that have parent headings but carry no path;
- sections on the skip list that are still indexed;
- posts with a subtitle that isn't searchable;
- passages the re-ranker would cut short, counted with its own tokenizer and a fixed allowance for the question;
- the number of posts and passages.

A count that needs the saved page SHALL leave out posts whose page can't be read, in both runs of a comparison, and SHALL read "not measured" when no page could be read. Without a skip list, its count SHALL read "not measured" too.

Given an earlier report, it SHALL show both values side by side. It SHALL print counts and post ids only, never post text.

#### Scenario: Before and after the extraction fix
- **WHEN** the report runs on the archive before and after the joined-words fix
- **THEN** the second report shows both counts, and posts with joined words has fallen to 0

#### Scenario: No side effects
- **WHEN** the report runs
- **THEN** no post file or index row changes, and no request reaches a newsletter site or Gemini

