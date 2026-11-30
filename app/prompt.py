"""Build the review-response prompt, with or without retrieved examples.

The base prompt is the same one generateAIResponse() sends in
Main_Controller.gs. Retrieval adds one section: up to three of the business's
own approved past responses, shown as voice examples.
"""
from __future__ import annotations

from retrieval import Retrieved


def system_prompt(client: dict, persona: dict, service: str, examples: list[Retrieved] | None = None) -> str:
    base = (
        f'You write public review responses for "{client["brand"]}" ({client["industry"]} in {client["city"]}).\n'
        f'PERSONA: {persona["tone"]}\n'
        f'SEO STRATEGY: {persona["keyword_strategy"]}\n'
        f'Target keywords: {client["keywords"]}\n'
        f'Service: {service} | City: {client["city"]}\n\n'
        "HARD RULES:\n"
        "- NEVER mention staff, technician, attorney, or employee by name.\n"
        f'- Forbidden phrases: {persona["forbidden_phrases"]}\n'
        f'- Naturally weave "{service} in {client["city"]}" into response.\n'
        "- Under 60 words. No AI references. End with community-focused close.\n"
    )
    if examples:
        lines = [
            "\nEXAMPLES OF OUR PAST RESPONSES (approved by the owner).",
            "Match their voice, warmth and sign-off. Do NOT copy their sentences, and do NOT reuse their",
            "specific details (jobs, problems, dates). Respond only to the new review.",
        ]
        for i, ex in enumerate(examples, 1):
            lines.append(f'{i}. ({ex.star_rating}-star review) "{ex.text}"')
        base += "\n".join(lines) + "\n"
    return base + "Output ONLY the response text. No preamble."


def user_message(star_rating: int, review_text: str) -> str:
    return f'Customer left a {star_rating}-star review: "{review_text}". Draft our public response.'
