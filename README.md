# Cal Assistant

Chat with your cal.com account: book, list, cancel and reschedule events in plain English.

## Setup
```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # add CAL_API_KEY (cal.com > Settings > Developer > API keys) and GEMINI_API_KEY (aistudio.google.com/apikey)
.venv/bin/python app.py   # open http://localhost:5001
```

## Layout
- `cal_client.py` – cal.com v2 REST wrapper (per-endpoint `cal-api-version` headers)
- `agent.py` – Gemini function-calling loop (6 tools; times shown in your cal.com timezone)
- `app.py` + `templates/index.html` – Flask server and chat UI

## Behaviour notes
- Cancel and reschedule are enforced in code to run only after you reply to a confirmation.
- Default model is `gemini-3.5-flash-lite`; override with `MODEL=` in `.env`. Free-tier quotas are per model and per day.
- On Google's free tier, prompts may be used to improve their products. Use a paid tier for real attendee data.
- Single user, local only: no login, and chat sessions live in memory.
