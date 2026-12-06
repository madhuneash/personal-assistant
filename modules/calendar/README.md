# assistant-calendar

## Set up once (you do this; the steps use your Google account)

1. At https://console.cloud.google.com create a project, e.g. "assistant".
2. APIs & Services > Library: enable **Google Calendar API**.
3. Google Auth Platform: set the app name and your email, audience **External**.
4. Data access: add the scope `.../auth/calendar.events` only.
5. Audience: **Publish app** (In production). Left in Testing, Google ends the sign-in after 7 days.
6. Clients > Create client > **Desktop app**. Download the JSON file. Keep it out of this repo.
7. Run, with the real path of the downloaded file:

       modules\calendar\calendar.cmd connect "C:\path\to\client_secret.json"

   Your browser opens. Google warns the app is unverified because it is your own; continue, then allow.
8. Delete the downloaded file. Check with `calendar.cmd status`, then restart Assistant.

## Say

- "What's on my calendar today?" (or tomorrow, on Friday, this week)
- "Add dentist to my calendar on Friday at 3 pm", then "Yes, add it"

No time given means all day; a timed event lasts one hour. Without am or pm, 8 to 11 is morning and 1 to 7 afternoon.
Assistant cannot change or delete events. "Good morning" includes today's events.

Switch off with `calendar: false` in `features.yaml`. Remove the sign-in with `calendar.cmd disconnect`.
