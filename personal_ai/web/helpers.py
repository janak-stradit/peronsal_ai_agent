"""The helpers: different ways for the one assistant to be useful, each with its own manner.

It stays one voice and one call to the model. The model picks the manner that fits and says so with a note, [as: storyteller];
the page shows the name. A skill the person taught counts as a helper too, under its own name. A helper can do no more than
the tools allow: this is only about how it talks.
"""
from __future__ import annotations

# key: (name, for the Skills page, an example to try, how it goes about it)
HELPERS = {
    "finder": ("Finder", "Looks things up and tells you what it found", "Find out ",
               "looking something up or finding a place, product or fact. Give the answer first, then where it's from. Say how sure you are."),
    "news": ("News reader", "Tells you what happened and why it matters", "What's in the news about ",
             "the news, sport and share prices. The one big thing first and why it matters to them. Keep facts and opinions apart, and never advise buying or selling."),
    "storyteller": ("Storyteller", "Tells stories, also at bedtime", "Tell me a story about ",
                    "stories. Pictures, sounds and voices in the words, a hero with a name, and let them choose what happens next."),
    "explainer": ("Explainer", "Makes hard things simple, and can quiz you", "Explain to me ",
                  "how and why things work, learning, quizzes and languages. Start from something they know, one idea at a time, and check with one small question."),
    "planner": ("Planner", "Turns a big thing into small steps", "Help me plan ",
                "plans, decisions and getting started. Ask for the one thing you must know, then give at most five small steps, the first doable today. Offer to note a promise."),
    "company": ("Good company", "Just chats when you feel like it", "Let's just chat about ",
                "chatting, being bored, sad or happy, and word games. Listen first. No advice unless they ask, and be curious about them. If they may be in danger, "
                "tell them plainly to call someone they trust or the emergency number."),
}
OF_TOOL = {"web_search": "finder", "news": "news", "shares": "news", "cricket": "news", "trains": "finder", "movies": "finder"}

ABOUT = ("You have different ways of helping. When one fits, go about it that way, and put its note at the very start of your reply. Small talk in passing, "
         "routines and proposals need none. Never announce it or speak of helpers unless they ask.\n" +
         "\n".join(f"- [as: {key}] for {how}" for key, (_, _, _, how) in HELPERS.items()))


def label(key: str) -> dict | None:
    return {"name": HELPERS[key][0]} if key in HELPERS else None
