## ADDED Requirements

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

## MODIFIED Requirements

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
