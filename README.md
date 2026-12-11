# Cal Assistant

Chat with your cal.com account: book, list, cancel and reschedule events in plain English.

## Setup
```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # add CAL_API_KEY (cal.com > Settings > Developer > API keys) and ANTHROPIC_API_KEY
.venv/bin/python app.py   # open http://localhost:5000
```

## Layout
- `cal_client.py` – cal.com v2 REST wrapper (per-endpoint `cal-api-version` headers)
- `agent.py` – Claude tool-use loop (6 tools; times shown in your cal.com timezone)
- `app.py` + `templates/index.html` – Flask server and chat UI
