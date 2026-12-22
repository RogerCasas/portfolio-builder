"""
A minimal client for a local chat model served by Ollama (copied from fund-doc-assistant, P1).

PLAN
  Everything runs on the user's laptop: no API key, no cost, and no client data sent
  to a third party. We ask the model for JSON that follows a schema (Ollama's
  `format` field), so the code never has to parse free text. Temperature 0 keeps
  answers repeatable, which the eval needs.
  The model is chosen with the OLLAMA_MODEL environment variable (default
  qwen2.5:7b); OLLAMA_URL points at a non-default Ollama host.
"""

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable

DEFAULT_CHAT_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b")
OLLAMA_CHAT_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434") + "/api/chat"

# A chat function takes (system prompt, user message, JSON schema) and returns the
# parsed JSON object. Tests pass a fake one; the app uses ollama_chat().
NUM_PREDICT = 1000
# Seconds per model call; CI runners are slower than a laptop (PB_LLM_TIMEOUT=600).
TIMEOUT = int(os.environ.get("PB_LLM_TIMEOUT", "240"))
RETRY_NOTE = (
    "\n\nYour previous reply was not valid JSON. Reply again with valid JSON only, "
    "short, and in the language the instructions ask for."
)

ChatFn = Callable[[str, str, dict[str, object]], dict[str, object]]


# GOAL:   one structured call to the local model.
# HOW:    POST /api/chat with stream=false, format=<schema>, temperature 0, a reply
#         length cap and a timeout (PB_LLM_TIMEOUT, default 240 s); parse the
#         message content as JSON.
#         If the JSON is broken (cut off at the cap, or the model drifted into
#         another language and never closed the string), retry once with a note
#         asking for a short reply in the requested language.
# RESULT: a dict matching the schema, or a RuntimeError that says how to fix the setup.
def ollama_chat(model: str = DEFAULT_CHAT_MODEL, url: str = OLLAMA_CHAT_URL) -> ChatFn:
    def chat(system: str, user: str, schema: dict[str, object]) -> dict[str, object]:
        try:
            return call(system, user, schema)
        except ValueError:
            return call(system, user + RETRY_NOTE, schema)

    def call(system: str, user: str, schema: dict[str, object]) -> dict[str, object]:
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "format": schema,
            # num_predict caps the reply: constrained JSON output can occasionally loop
            # (repeating whitespace) until the timeout (P1 lesson).
            "options": {"temperature": 0, "num_predict": NUM_PREDICT},
        }
        request = urllib.request.Request(
            url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                content = json.loads(response.read())["message"]["content"]
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise RuntimeError(
                    f"Ollama has no model {model!r}. Run `ollama pull {model}`."
                ) from error
            raise RuntimeError(f"Ollama chat failed ({error}).") from error
        except OSError as error:
            raise RuntimeError(f"Ollama chat failed ({error}). Is Ollama running?") from error
        try:
            return json.loads(content)
        except json.JSONDecodeError as error:  # e.g. cut off by num_predict
            if user.endswith(RETRY_NOTE):
                raise RuntimeError(f"Model returned invalid JSON: {content[:200]!r}") from error
            raise ValueError("invalid JSON") from error

    return chat
