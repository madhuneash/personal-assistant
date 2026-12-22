# Feature selection

| Feature | Choice | Notes |
|---|---|---|
| F3 Quick notes and voice capture | Build now | Built: `modules/notes`. Review job not built |
| F15 Shared family lists | Build now | Built admin only; sharing waits for the per-person store |
| F25 Birthday and anniversary reminders | Build now | Built; mentioned when the laptop greets the admin; no phone list yet |
| F14 Morning briefing | Build now | Built on request ("Good morning"); not scheduled; no calendar or spending |
| F4 Google Calendar | Build now | Read and add (after spoken yes); `modules/calendar`. Waits for the owner's Google sign-in |
| F5 LinkedIn drafts | Build now | Drafts only, from spoken topic or git commit subjects; `modules/linkedin`. No posting or schedule |
| Stock watchlist alerts and outlooks | Build now | Built: `modules/stocks` (hourly alerts, event memory, `stock_outlook` tool) and the phone inbox with pop-ups |

All other features: not yet decided. The Stage 2 plan (`docs/hermes-plan.md`) is still unwritten.
