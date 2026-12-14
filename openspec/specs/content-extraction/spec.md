# content-extraction Specification

## Purpose
Turning each fetched post page into clean Markdown with metadata (title, date, author, categories), keeping the post's own words and structure.
## Requirements
### Requirement: Article body only
For a Ghost source, the system SHALL extract only the article body (the `.gh-content` element inside `article.gh-article`). It MUST remove the paywall call-to-action box (`.gh-post-upgrade-cta`), navigation, header, footer, subscribe or upgrade boxes, share buttons, related-post widgets, comments, and images including captions and alt text. Substack bodies follow `substack-platform`.

#### Scenario: Post page with clutter
- **WHEN** a saved Ghost post page contains a nav bar, a subscribe box, share buttons, a related-posts widget, a comment thread and a figure with a caption
- **THEN** the extracted text contains none of the nav, subscribe, share, related, comment or caption text, and no image alt text

### Requirement: Strip newsletter boilerplate
The system SHALL remove the standard newsletter intro paragraphs from the top of the article body: leading paragraphs whose text starts with "Welcome to my newsletter!" or "Free members can read", or with any prefix listed in the optional `boilerplate_prefixes` setting of the local `config.yaml` (whitespace-normalised). Site-specific prefixes SHALL live only in the local config, never in the repository. It MUST stop at the first paragraph that does not match, and MUST NOT remove matching text elsewhere in the body; repeated paragraphs elsewhere are removed at index time by the search boilerplate filter.

#### Scenario: Standard intro
- **WHEN** a post body opens with the "Welcome to my newsletter!" and "Free members can read" paragraphs
- **THEN** neither paragraph, nor any link inside them, appears in `text`, `sections` or `links`

#### Scenario: Configured intro
- **WHEN** `boilerplate_prefixes` lists "Hello from the example letter" and a post opens with a paragraph starting with those words, followed by "Free members can read…"
- **THEN** both paragraphs are removed

#### Scenario: Post-specific italic opener
- **WHEN** a post opens with its own italic note such as "I'm writing about something different today!"
- **THEN** that note is kept

### Requirement: Heading-based sections
The system SHALL preserve heading structure and split the body into `sections`, each with `heading`, `level`, `text` and `parents`: the headings it sits under, outermost first. A section's parents are the nearest earlier headings of each higher rank (`h2` above `h3`), found from every heading in the body, including a heading with no text of its own. Text before the first heading MUST become a section with `heading: null` and `level: 0`. Text before the first heading has no parents. Empty sections MUST be dropped; a dropped heading still appears in the `parents` of the sections under it.

#### Scenario: Intro and two headings
- **WHEN** a post has an intro paragraph, an `<h2>Why promotions stall</h2>` and an `<h3>Example</h3>`
- **THEN** sections are `[{null, 0, intro}, {"Why promotions stall", 2, ...}, {"Example", 3, ...}]`, and the parents of "Example" are `["Why promotions stall"]`

#### Scenario: Heading with no text of its own
- **WHEN** an `<h2>Running meetings</h2>` is followed at once by an `<h3>Agendas</h3>` and a paragraph
- **THEN** there is one section, "Agendas", whose parents are `["Running meetings"]`

#### Scenario: Next top-level heading
- **WHEN** an `<h2>` follows sections under an earlier `<h2>`
- **THEN** its parents are empty

### Requirement: Text equals joined sections
The post `text` SHALL equal the `sections[].text` values joined with `"\n\n"`.

#### Scenario: Invariant holds
- **WHEN** any post is extracted
- **THEN** `"\n\n".join(s["text"] for s in sections) == text`

### Requirement: Metadata extraction
The system SHALL fill `title`, `subtitle`, `author`, `published_date` and `summary` from page meta tags (`og:*`, `article:*`, JSON-LD) first, and SHALL fall back to visible elements such as `<h1>` when a meta value is missing. `summary` SHALL be the meta description, or the first ~2 sentences of `text` when there is none. `subtitle` SHALL be `null` when absent.

#### Scenario: Meta tags present
- **WHEN** a page has `og:title`, `article:published_time` and JSON-LD author
- **THEN** those values fill `title`, `published_date` (as `YYYY-MM-DD`) and `author`

#### Scenario: Missing og:title
- **WHEN** a page has no `og:title` or JSON-LD headline
- **THEN** `title` comes from the page's `<h1>`

### Requirement: In-body links
The system SHALL collect links inside the article body only, each as `{text, url}` with absolute URLs.

#### Scenario: Links in body and footer
- **WHEN** the body has two links and the footer has five
- **THEN** `links` holds only the two body links

### Requirement: Paywall detection
The system SHALL compute `word_count` from `text`. For a Ghost source it SHALL set `status: "partial"` when `word_count < min_word_count` (default 300) or when the paywall box (`.gh-post-upgrade-cta`) is present inside the article body; otherwise `status: "ok"`. Substack paywall detection follows `substack-platform`.

#### Scenario: Truncated paid post
- **WHEN** a paid Ghost post's extracted text has 120 words
- **THEN** its status is `partial`

#### Scenario: Paywall box inside the body
- **WHEN** a signed-in Ghost page shows a 700-word preview followed by the `.gh-post-upgrade-cta` box inside `.gh-content` (for example a free member reading a paid post)
- **THEN** its status is `partial`

#### Scenario: Paywall class only in page CSS
- **WHEN** the page's `<style>` mentions `.gh-post-upgrade-cta` but the article body has no such element
- **THEN** the status is decided by word count alone

#### Scenario: Full post
- **WHEN** a post's extracted text has 2140 words
- **THEN** its status is `ok` and `word_count` is 2140

### Requirement: Offline re-extraction
Extraction SHALL read only from `data/raw/` and MUST NOT make network requests.

#### Scenario: Extract without network
- **WHEN** `archive extract` runs with networking disabled and raw HTML cached
- **THEN** it completes and writes post JSON files

### Requirement: Words stay apart
Extraction SHALL keep words separate wherever the page shows them apart: at a line break, between a list item and the lists nested in it, between nested list items, and between paragraphs inside one block. Inline formatting (bold, italics, links) inside a word MUST NOT split it. Both extraction paths (the main extractor and the HTML fallback) SHALL follow this rule.

#### Scenario: Line break between sentences
- **WHEN** a paragraph holds "One ends here.", a `<br>`, and "Two starts here."
- **THEN** the text is "One ends here. Two starts here."

#### Scenario: Nested list
- **WHEN** a list item "Parent item" holds a nested list with "Child one" and "Child two"
- **THEN** the text holds "Parent item Child one Child two", with the words apart

#### Scenario: Formatting inside a word
- **WHEN** a paragraph holds `re<b>write</b>`
- **THEN** the text is "rewrite"

