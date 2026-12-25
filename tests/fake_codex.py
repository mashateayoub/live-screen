"""Stands in for `codex app-server`: enough of its protocol to test the voice client."""

import json
import signal
import sys

log = open(sys.argv[1], "a")
turn = 0
problem = sys.argv[2] if len(sys.argv) > 2 else None
if problem == "hang":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # and won't go quietly


def send(**message):
    print(json.dumps(message), flush=True)


def event(method, **params):
    send(method=method, params={"threadId": "t1", **params})


def say(text):
    event("item/started", turnId=f"turn{turn}", item={"type": "agentMessage", "id": "m"})
    for word in text.split(" "):
        event("item/agentMessage/delta", turnId=f"turn{turn}", itemId="m", delta=word + " ")
    event("item/completed", turnId=f"turn{turn}", item={"type": "agentMessage", "id": "m"})


def finish(status, error=None):
    event("turn/completed", turn={"id": f"turn{turn}", "status": status, "error": error})


for line in sys.stdin:
    message = json.loads(line)
    log.write(line)
    log.flush()
    method, id = message.get("method"), message.get("id")
    if method == "initialize":
        send(id=id, result={})
    elif method == "thread/start" and problem == "refuse":
        send(id=id, error={"code": 1, "message": "not signed in"})
    elif method == "thread/start" and problem == "hang":
        pass
    elif method == "thread/start":
        send(id=id, result={"thread": {"id": "t1"}})
    elif method == "mcpServer/tool/call":
        send(
            id=id,
            result={
                "content": [
                    {"type": "text", "text": "Screen version 1"},
                    {"type": "image", "data": "QUJD", "mimeType": "image/jpeg"},
                ]
            },
        )
    elif method == "turn/start":
        turn += 1
        text = message["params"]["input"][0]["text"]
        send(id=id, result={"turn": {"id": f"turn{turn}"}})
        if "crash" in text:
            sys.exit(1)
        if "approve" in text:  # ask for permission and report what we were told
            send(id=99, method="mcpServer/elicitation/request", params={})
            answer = json.loads(sys.stdin.readline())
            say("allowed" if "result" in answer else "refused")
            finish("completed")
        elif "fail" in text:
            finish("failed", {"message": "usage limit reached"})
        elif "long" in text:
            say("Working on it.")  # then nothing until it is interrupted
        else:
            say("Hello there.")
            finish("completed")
    elif method == "turn/interrupt":
        send(id=id, result={})
        finish("interrupted")
