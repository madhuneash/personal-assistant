# assistant-linkedin

Drafts only. Nothing is posted and no LinkedIn sign-in is needed.

- Say "Draft a LinkedIn post about ..." or "... about my recent work".
- Drafts are saved in `%USERPROFILE%\.assistant\drafts`. Edit and paste into LinkedIn yourself.
- For "my recent work", first add project folders:

      modules\linkedin\linkedin.cmd add-repo "C:\path\to\project"

  Only commit subject lines from the last 14 days are used, and they go only to the local model.
  Check each draft for anything private (employer or client work especially).
- Typed instead of spoken: `linkedin.cmd draft "your topic"`.

## Picture cards

1. Put your badge images (PNG, JPG, SVG, WebP or PDF, first page only; up to four) in `%USERPROFILE%\.assistant\badges`.
2. Run `linkedin.cmd card "Two certifications unlocked"` for one card in each theme (nebula, circuit, hologram),
   or add a theme name for just one. By voice: "Make a LinkedIn card about my certifications".

Cards are 1200 x 1200 PNG files in the drafts folder. Badges are only scaled, never redrawn.

Switch off with `linkedin_drafts: false` in `features.yaml`.
