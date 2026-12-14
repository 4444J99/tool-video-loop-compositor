# Process page print preview (#657)

Rendered with Chromium `page.pdf()` (A4, print media) from the staged `process.html`.

- **Before** (main `da92a71`): the shared print rule hides `.process-graphic`, so the printout is the heading,
  introduction and entry list only (5 sheets); the drawn timeline is missing.
- **After** (`src/simvltanea/browser/process_print.py`): the heading, introduction and the drawn timeline
  (repainted for white paper, with its numbered legend) fit the first sheet; the entry list starts on sheet 2
  with each entry kept whole (7 sheets).

`browser_shell.py` is untouched: the layout is a print-only `<style>` that `browser_studio.studio_files()` adds to
`process.html`, so no other page carries it. `test_process_print.py` pins the scoping and, where Python Playwright
is installed, renders the PDF and checks the graphic is shown on paper, above the entry list.
