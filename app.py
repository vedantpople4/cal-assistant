import uuid

from dotenv import load_dotenv
load_dotenv()

from flask import Flask, jsonify, render_template, request  # noqa: E402

import agent  # noqa: E402
import cal_client as cal  # noqa: E402

app = Flask(__name__)
SESSIONS = {}
_me = {}


def ctx():
    if not _me:
        m = cal.me()
        _me.update(tz=m.get("timeZone") or "UTC", name=m.get("name") or m.get("username"), email=m.get("email"))
    return _me


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/chat")
def chat():
    sid = request.json.get("session") or str(uuid.uuid4())
    hist = SESSIONS.setdefault(sid, [])
    hist.append({"role": "user", "content": request.json["message"]})
    try:
        reply = agent.chat(hist, ctx())
    except Exception as e:
        hist.pop()
        return jsonify(session=sid, reply=f"Error: {e}"), 500
    return jsonify(session=sid, reply=reply)


if __name__ == "__main__":
    app.run(port=5000, debug=False)
