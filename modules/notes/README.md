# assistant-notes

Say these to Assistant after your voice is recognised (or on your paired phone).

- "Good morning" or "Brief me": date, birthdays within a week, lists, latest note and weather. Set the town once with
  "My town is ..." (only the town name goes to web search)
- "Take a note that ...", "Read my notes", "Delete my last note", "Delete all my notes"
- "Add milk and eggs to the shopping list", "What's on the shopping list?", "Remove eggs from the shopping list",
  "Clear the shopping list" (also "to do list", "packing list" and so on)
- "Remember Priya's birthday is 4 March", "When is Priya's birthday?", "Any birthdays coming up?",
  "Forget Priya's birthday"

Assistant mentions birthdays due today or tomorrow when it first greets you in a conversation.

Admin only for now: lists are not yet shared with family members. The data moves to the per-person store later.
Passwords, codes and account numbers are refused.

Switch off with `notes: false` in `features.yaml`, then restart Assistant.
Tests: `pytest modules/notes`.
