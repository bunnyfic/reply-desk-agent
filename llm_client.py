from openai import OpenAI

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
SKIPPED_MODEL_TERMS = ("whisper", "guard", "tts", "orpheus")


def create_groq_client(api_key: str) -> OpenAI:
    return OpenAI(api_key=api_key, base_url=GROQ_BASE_URL)


def available_groq_models(client: OpenAI) -> list[str]:
    return sorted(
        model.id
        for model in client.models.list()
        if not any(term in model.id.lower() for term in SKIPPED_MODEL_TERMS)
    )


def draft_reply(
    client: OpenAI,
    model: str,
    system_prompt: str,
    email: str,
    notes: str,
) -> str | None:
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": f"Email received:\n{email}\n\nMy notes: {notes or 'none'}",
            },
        ],
    )
    return response.choices[0].message.content
