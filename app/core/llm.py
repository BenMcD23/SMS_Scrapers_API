"""The squadron's LLM client — model preference chain and the calls behind it.

Models are tried in order until one answers. Nemotron 3 Ultra on NVIDIA's free
endpoint leads: GLM-5.3 led until NVIDIA retired it on 2026-10-28 (calls got a
410 and everything quietly ran on Groq). Kimi K2.6 scores higher on paper but
404s for our key despite being in NVIDIA's catalogue; Nemotron passed every
assistant_eval case at ~10-15s an answer. NVIDIA's free tier caps requests per minute (~40, shared across the whole API key) rather
than per day, so a month of texts never runs it dry — bursts just wait. Only one
NVIDIA model is in the chain: they all share that one key's limit, so a second
would fail at the same moment as the first. Gemini 3.8 Flash comes next but allows
only 20 requests/day, then Gemini 3.5 Flash Lite (500/day; Google had been
answering "gemini-2.5-flash" with it), with Groq's gpt-oss-120b (100/day) as the
final fallback. All are thinking models — keep token budgets high enough
that reasoning doesn't starve the actual answer.

Shared by every AI feature (parade-night texts, NCO appraisals, JI/AO
descriptions, inspection analysis) so the chain, the quota fallback and the
model labels are defined once. Callers get back the model id that actually
answered, so the UI can say a fallback was used.
"""

import logging
import time

import httpx

from core.config import GEMINI_API_KEY, GROQ_API_KEY, NVIDIA_API_KEY

logger = logging.getLogger(__name__)

GEMINI_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite"]
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# NVIDIA and Groq both speak the OpenAI chat-completions API, so one caller does
# both — only the base URL, key and payload extras differ.
NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NVIDIA_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
# Nemotron reasons before it answers; 16k (NVIDIA's own example budget) keeps the
# reasoning from eating the whole budget before the answer starts.
NVIDIA_MAX_TOKENS = 16384

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "openai/gpt-oss-120b"

# Preference order, best first. Anything other than the first entry means we fell
# back — NVIDIA's per-minute limit is waited out rather than fallen back on, so in
# practice that means NVIDIA errored or the key is missing.
MODEL_PREFERENCE = [NVIDIA_MODEL, *GEMINI_MODELS, GROQ_MODEL]
PRIMARY_MODEL = MODEL_PREFERENCE[0]

# Added to the system prompt of every feature whose output people read, so it
# sounds like a member of staff wrote it. The parade-night texts have their own
# rules and examples instead.
PLAIN_ENGLISH = (
    "Write the way a member of staff would: short, complete sentences and everyday words, "
    "in a tone fit to send. Join closely related facts, but keep every sentence under "
    "25 words. Do not join parts of a sentence with any kind of dash; use a comma, full "
    "stop or brackets. No stock phrases and no filler. Say only what the input says, "
    "even if that makes the answer very short."
)

MODEL_LABELS = {
    NVIDIA_MODEL: "Nemotron 3 Ultra",
    "gemini-3.8-flash": "Gemini 3.8 Flash",
    "gemini-3.5-flash-lite": "Gemini 3.5 Flash Lite",
    # No longer in the chain, but stored on rows generated before the switch.
    "gemini-2.5-flash": "Gemini 2.5 Flash",
    "gemini-3.5-flash": "Gemini 3.5 Flash",
    "z-ai/glm-5.2": "GLM 5.2",
    "z-ai/glm-5.3": "GLM 5.3",
    "openai/gpt-oss-120b": "Groq gpt-oss-120b",
}


def model_label(model_id: str | None) -> str:
    if not model_id:
        return "Unknown"
    return MODEL_LABELS.get(model_id, model_id)


def _call_gemini(model: str, prompt: str, system_prompt: str,
                 temperature: float, max_tokens: int) -> str:
    resp = httpx.post(
        GEMINI_URL.format(model=model) + f"?key={GEMINI_API_KEY}",
        json={
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        },
        timeout=120,
    )
    data = resp.json()
    if "candidates" not in data:
        if resp.status_code == 429:
            raise RuntimeError("rate limited (free tier quota)")
        raise RuntimeError(f"Gemini API error: {resp.text[:200]}")

    parts = data["candidates"][0]["content"].get("parts", [])
    return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()


def _post_openai(url: str, api_key: str | None, key_name: str, payload: dict) -> dict:
    """POST to an OpenAI-compatible chat endpoint and return the first
    choice's message. Shared by plain generation and tool calling."""
    if not api_key:
        raise RuntimeError(f"{key_name} not configured")

    # Generating a whole month of texts trips the free tiers' per-minute limits
    # (Groq counts tokens, NVIDIA counts requests), so wait out 429s instead of
    # failing the batch.
    for _ in range(5):
        resp = httpx.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
            timeout=120,
        )
        if resp.status_code != 429:
            break
        time.sleep(min(float(resp.headers.get("retry-after", 10)) + 1, 60))

    data = resp.json()
    if "choices" not in data:
        raise RuntimeError(f"{payload['model']} API error: {resp.text[:200]}")
    return data["choices"][0]["message"]


def _call_openai_compatible(url: str, api_key: str | None, key_name: str, model: str,
                            prompt: str, system_prompt: str, temperature: float,
                            max_tokens: int, **extras) -> str:
    message = _post_openai(url, api_key, key_name, {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        **extras,
    })
    return (message.get("content") or "").strip()


def chat(messages: list[dict], tools: list[dict], *, models: list[str], temperature: float = 0.2,
         max_tokens: int = 8000, groq_max_tokens: int | None = None) -> tuple[dict, str]:
    """One turn of a tool-calling conversation: (assistant message, model id).
    The message has `content` and/or `tool_calls` in the OpenAI shape.

    For callers that let the model look things up (the squadron assistant).
    Asking for lookups in the API's own `tools` field, rather than as JSON in
    the reply text, is what makes them reliable: each provider trains its
    models on that format (gpt-oss on Groq otherwise writes calls in its own
    shape). OpenAI-compatible models only, so Gemini isn't offered here.
    """
    last_error: Exception | None = None
    for model in models:
        try:
            if model == NVIDIA_MODEL:
                url, key, key_name, extras = NVIDIA_URL, NVIDIA_API_KEY, "NVIDIA_API_KEY", {
                    "max_tokens": NVIDIA_MAX_TOKENS}
            elif model == GROQ_MODEL:
                # More thinking than the texts get: choosing tools well is the job here.
                url, key, key_name, extras = GROQ_URL, GROQ_API_KEY, "GROQ_API_KEY", {
                    "max_tokens": groq_max_tokens or max_tokens, "reasoning_effort": "medium"}
            else:
                raise RuntimeError(f"{model} can't call tools here")
            message = _post_openai(url, key, key_name, {
                "model": model, "messages": messages, "tools": tools, "tool_choice": "auto",
                "temperature": temperature, **extras,
            })
            return message, model
        except Exception as e:
            last_error = e
            logger.error(f"{model} failed, trying next: {e}")
    raise RuntimeError(f"every model in the chain failed; last error: {last_error}")


def generate(prompt: str, system_prompt: str, *, temperature: float = 0.6,
             max_tokens: int = 8000, groq_max_tokens: int | None = None,
             models: list[str] | None = None) -> tuple[str, str]:
    """Try each model in preference order; return (output_text, model_id used).

    ``models`` overrides the chain for a caller whose prompt the default leader
    can't handle (see the NCO appraisals).

    ``groq_max_tokens`` caps the fallback separately — Groq bills a much smaller
    free-tier budget, and its answers don't need Gemini's thinking headroom.
    """
    last_error: Exception | None = None
    for model in models or MODEL_PREFERENCE:
        try:
            output = _call_model(model, prompt, system_prompt, temperature,
                                 max_tokens, groq_max_tokens)
            # A thinking model can spend its whole budget reasoning and return
            # nothing with a 200.
            if not output:
                raise RuntimeError("empty reply")
            return output, model
        except Exception as e:
            last_error = e
            logger.error(f"{model} failed, trying next: {e}")
    raise RuntimeError(f"every model in the chain failed; last error: {last_error}")


def _call_model(model: str, prompt: str, system_prompt: str, temperature: float,
                max_tokens: int, groq_max_tokens: int | None) -> str:
    if model in GEMINI_MODELS:
        if not GEMINI_API_KEY:
            raise RuntimeError("GEMINI_API_KEY not configured")
        return _call_gemini(model, prompt, system_prompt, temperature, max_tokens)
    if model == NVIDIA_MODEL:
        return _call_openai_compatible(
            NVIDIA_URL, NVIDIA_API_KEY, "NVIDIA_API_KEY", model,
            prompt, system_prompt, temperature, NVIDIA_MAX_TOKENS,
        )
    return _call_openai_compatible(
        GROQ_URL, GROQ_API_KEY, "GROQ_API_KEY", model,
        prompt, system_prompt, temperature, groq_max_tokens or max_tokens,
        reasoning_effort="low",
    )
