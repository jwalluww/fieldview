# FieldViewSports

## Project context

- Read the root [PROJECT.md](PROJECT.md) for shared context and the relevant sport's `PROJECT.md` before working on that sport. Follow any cross-sport references in those files.
- Use these files as the technical source of truth and update them when behavior changes. For each approved feature change, record any relevant new product decisions, deferred ideas, and roadmap changes in the root or sport-specific `PROJECT.md` where they apply.
- Follow the existing architecture, conventions, and documented decisions. Preserve existing functionality and unrelated user changes.

## Verification and deployment

- Use the existing Python virtual environment (`fieldview_env/Scripts/python.exe` on Windows) where appropriate. Verify real data sources before relying on assumptions about their availability, shape, or contents.
- Run the appropriate automated tests and browser regression checks using the documented setup and real data. Report any checks that access or tooling prevented you from completing.
- Review the actual diff before committing. For approved implementation tasks, commit and push directly to the production branch after successful verification. Confirm the GitHub Pages deployment and check the live behavior when possible. Report only what you verified.
- Run production scrapers or overwrite production data only when needed for the approved task. Ask before destructive operations, adding paid services, or making major architectural changes.

## Completion reports

- Keep reports concise and numbered. State what is live, what requires a future pipeline run, any outstanding issues, and any steps the owner needs to take. End with a plain-language TLDR.
