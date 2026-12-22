"""Search Agent: a read-only shopping assistant for buyers.

    start_turn -> plan --+--> catalogue --+--> education --> respond
                         +--> compare ----+        ^            |
                         +--> education ---------- +            v
                         +--> respond (clarify / refuse / off topic)   END

One pass, no loops: each tool runs at most once per message. The model plans (which
tools, with which filters) and writes the final wording; every fact it may state comes
from tools that read the database. The model cannot reach any write operation because
none is wired into this graph.
"""

import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.agent_prompts import SEARCH_PLAN_SYSTEM, SEARCH_REPLY_SYSTEM
from app.ai.graph.common import history, latest_user_text, user_texts
from app.ai.graph.state import SearchState
from app.ai.grounding import ungrounded_numbers
from app.ai.prompts import render_context
from app.ai.providers.base import ChatProvider, EmbeddingProvider
from app.ai.safety import neutralise
from app.ai.schemas.agents import SearchPlan, SearchReply
from app.ai.schemas.rag import RetrievedChunk
from app.ai.tools import catalogue
from app.ai.tools.knowledge import retrieve_knowledge
from app.core.config import Settings
from app.core.errors import DomainError
from app.models import KnowledgeAudience

logger = logging.getLogger("app.ai")

REFUSAL = (
    "I can only search, compare and explain; I can't buy, bid, pay or change anything "
    "for you. Open the product page to bid or add to cart, then check out to complete a "
    "purchase."
)
OFF_TOPIC = "I can help you find products on this marketplace and explain what to look for. What are you shopping for?"
NO_COMPARISON = "Tell me which products to compare (for example, ask me to search first, then compare two of the results)."
NO_KNOWLEDGE = "I couldn't find that in the buyer guides, so I'd rather not guess."


@dataclass
class SearchDeps:
    session: AsyncSession
    settings: Settings
    chat: ChatProvider
    embedder: EmbeddingProvider


def _card_line(card: dict[str, Any]) -> str:
    extra = ""
    if card.get("auction_status"):
        extra = f", auction {card['auction_status']}, {card.get('bid_count') or 0} bids"
    return f"{card['title']}: INR {card['price']} ({card['listing_type']}, stock {card['stock']}{extra})"


def _summary(cards: list[dict[str, Any]]) -> str:
    return "Matching products:\n" + "\n".join(f"- {_card_line(c)}" for c in cards)


def _no_products(plan: dict[str, Any]) -> str:
    return (
        "I couldn't find any active products matching that"
        + (f" ({', '.join(plan['keywords'])})" if plan.get("keywords") else "")
        + ". Try fewer keywords, another category or a wider budget."
    )


def build_search_graph(
    deps: SearchDeps, checkpointer: BaseCheckpointSaver | None
) -> CompiledStateGraph:
    settings = deps.settings

    async def start_turn(state: SearchState) -> dict[str, Any]:
        return {
            "plan": None,
            "products": [],
            "knowledge": [],
            "notes": [],
            "reply": None,
        }

    async def plan(state: SearchState) -> dict[str, Any]:
        categories = await catalogue.category_choices(deps.session)
        recent = state.get("last_products", [])
        system = SEARCH_PLAN_SYSTEM.format(
            categories="\n".join(f"{slug}: {name}" for slug, name in categories)
            or "(none)",
            recent="\n".join(f"{p['id']}: {neutralise(p['title'])}" for p in recent)
            or "(none)",
        )
        messages = [
            SystemMessage(system),
            *history(state, settings.agent_history_messages),
            HumanMessage(
                f"<user_message>\n{neutralise(latest_user_text(state))}\n</user_message>"
            ),
        ]
        result = await deps.chat.generate_structured(messages, SearchPlan)
        known = {p["id"] for p in recent}
        result.compare_product_ids = [
            i for i in result.compare_product_ids if i in known
        ]
        if result.category_slug not in {slug for slug, _ in categories}:
            result.category_slug = None
        return {"plan": result.model_dump()}

    def route_after_plan(state: SearchState) -> str:
        intent = state["plan"]["intent"]
        return {
            "SEARCH": "catalogue",
            "COMPARE": "compare",
            "EDUCATION": "education",
        }.get(intent, "respond")

    def route_after_products(state: SearchState) -> str:
        return "education" if state["plan"].get("education_query") else "respond"

    async def catalogue_node(state: SearchState) -> dict[str, Any]:
        plan_ = SearchPlan.model_validate(state["plan"])
        categories = {
            slug for slug, _ in await catalogue.category_choices(deps.session)
        }
        cards = await catalogue.search_catalogue(
            deps.session, plan_, categories, settings.agent_max_products
        )
        return {"products": [c.model_dump(mode="json") for c in cards]}

    async def compare_node(state: SearchState) -> dict[str, Any]:
        ids = [uuid.UUID(i) for i in state["plan"]["compare_product_ids"]]
        cards = await catalogue.products_for_comparison(deps.session, ids)
        notes = (
            []
            if len(cards) >= 2
            else ["Fewer than two of those products are available to compare."]
        )
        return {"products": [c.model_dump(mode="json") for c in cards], "notes": notes}

    async def education_node(state: SearchState) -> dict[str, Any]:
        query = state["plan"].get("education_query") or latest_user_text(state)
        try:
            chunks = await retrieve_knowledge(
                deps.session, deps.embedder, settings, KnowledgeAudience.BUYER, query
            )
        except DomainError as error:  # knowledge is optional: answer without it
            logger.warning(
                "agent knowledge lookup failed kind=%s", type(error).__name__
            )
            return {
                "notes": [
                    *state.get("notes", []),
                    "Buyer guides were unavailable for this answer.",
                ]
            }
        return {"knowledge": [c.model_dump(mode="json") for c in chunks]}

    async def respond(state: SearchState) -> dict[str, Any]:
        plan_ = state["plan"]
        intent = plan_["intent"]
        products = state.get("products", [])
        notes = list(state.get("notes", []))
        chunks = [RetrievedChunk.model_validate(c) for c in state.get("knowledge", [])]
        recommended: list[str] = []
        cited: list[dict[str, Any]] = []

        if intent == "ACTION_REQUEST":
            message = REFUSAL
        elif intent == "OFF_TOPIC":
            message = OFF_TOPIC
        elif intent == "CLARIFY":
            message = (
                plan_.get("clarifying_question")
                or "Could you tell me a bit more about what you need?"
            )
        elif not products and not chunks:
            message = {
                "SEARCH": _no_products(plan_),
                "COMPARE": NO_COMPARISON,
            }.get(intent, NO_KNOWLEDGE)
        else:
            message, recommended, cited = await _compose(state, products, chunks, notes)

        shown = [p for p in products if p["id"] in recommended] or products
        return {
            "messages": [AIMessage(message)],
            "reply": {
                "message": message,
                "intent": intent,
                "product_ids": [p["id"] for p in shown],
                "citations": cited,
                "notes": notes,
            },
            "last_products": [{"id": p["id"], "title": p["title"]} for p in shown]
            or state.get("last_products", []),
        }

    async def _compose(
        state: SearchState,
        products: list[dict[str, Any]],
        chunks: list[RetrievedChunk],
        notes: list[str],
    ) -> tuple[str, list[str], list[dict[str, Any]]]:
        question = latest_user_text(state)
        product_text = "\n".join(
            json.dumps(
                {
                    k: (neutralise(str(v)) if isinstance(v, str) else v)
                    for k, v in p.items()
                    if k != "primary_image_url"
                },
                ensure_ascii=False,
            )
            for p in products
        )
        context, used = render_context(chunks, settings.ai_max_context_chars)
        prompt = (
            f"<products>\n{product_text or '(none)'}\n</products>\n\n"
            f"<knowledge>\n{context or '(none)'}\n</knowledge>\n\n"
            f"<question>\n{neutralise(question)}\n</question>"
        )
        messages = [
            SystemMessage(SEARCH_REPLY_SYSTEM),
            *history(state, settings.agent_history_messages),
            HumanMessage(prompt),
        ]
        reply = await deps.chat.generate_structured(messages, SearchReply)

        by_id = {p["id"]: p for p in products}
        recommended = [
            i for i in dict.fromkeys(reply.recommended_product_ids) if i in by_id
        ]
        if len(recommended) != len(set(reply.recommended_product_ids)):
            notes.append(
                "Some recommendations were not in the catalogue results and were dropped."
            )
        chunk_ids = {str(c.chunk_id): c for c in used}
        cited = []
        for citation in reply.citations:
            chunk = chunk_ids.get(citation.chunk_id)
            if chunk is None:
                notes.append(
                    "A source cited by the model was not retrieved and was dropped."
                )
                continue
            cited.append(
                {
                    "chunk_id": citation.chunk_id,
                    "source": chunk.source,
                    "title": chunk.title,
                    "quote": None,
                }
            )
        corpus = [product_text, context, *user_texts(state["messages"])]
        invented = ungrounded_numbers(reply.message, corpus, {len(products), len(used)})
        if invented:  # the wording contains figures no tool returned
            logger.warning("agent reply replaced: ungrounded numbers=%d", len(invented))
            notes.append(
                "The written answer was replaced because it contained unverified figures."
            )
            return (
                (_summary(products) if products else NO_KNOWLEDGE),
                recommended,
                cited,
            )
        return reply.message, recommended, cited

    graph = StateGraph(SearchState)
    graph.add_node("start_turn", start_turn)
    graph.add_node("plan", plan)
    graph.add_node("catalogue", catalogue_node)
    graph.add_node("compare", compare_node)
    graph.add_node("education", education_node)
    graph.add_node("respond", respond)
    graph.add_edge(START, "start_turn")
    graph.add_edge("start_turn", "plan")
    graph.add_conditional_edges(
        "plan", route_after_plan, ["catalogue", "compare", "education", "respond"]
    )
    graph.add_conditional_edges(
        "catalogue", route_after_products, ["education", "respond"]
    )
    graph.add_conditional_edges(
        "compare", route_after_products, ["education", "respond"]
    )
    graph.add_edge("education", "respond")
    graph.add_edge("respond", END)
    return graph.compile(checkpointer=checkpointer)
