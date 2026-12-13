## ADDED Requirements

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

## MODIFIED Requirements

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
