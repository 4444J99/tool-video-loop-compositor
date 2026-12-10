# Process page print preview (#657)

Rendered with Chromium `page.pdf()` (A4, print media) from the staged `process.html`.

- `before-1.png`: first sheet on main (`da92a71`). The drawn timeline is hidden by the shared print rule; the
  page is the heading, introduction and the entry list (5 sheets).
- `after-1.png`: first sheet with `process_print.py`. Heading, introduction and the drawn timeline (repainted
  for white paper, legend included) fit one sheet; the entry list starts on sheet 2, entries kept whole (7 sheets).

`src/simvltanea/browser/browser_shell.py` is untouched: the layout is a print-only `<style>` added to
`process.html` by `browser_studio.studio_files()`.
