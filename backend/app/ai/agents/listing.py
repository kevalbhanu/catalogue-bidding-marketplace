"""Listing Agent: turns a seller's messages into a validated listing DRAFT.

    start_turn -> extract -> merge --+--> question --------------------> respond
                                     +--> respond (publish request / off topic)
                                     +--> guidelines --> write? --> validate --> respond

The draft is returned for the seller to review; the agent has no tool that creates,
updates or publishes a product. Only facts the seller typed enter the draft: extracted
values that do not appear in the seller's own words are dropped and reported, and a
generated description may not contain numbers that are not already facts.
"""

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.agent_prompts import LISTING_EXTRACT_SYSTEM, LISTING_WRITE_SYSTEM
from app.ai.graph.common import history, latest_user_text, user_texts
from app.ai.graph.state import ListingState
from app.ai.grounding import number_spans, numbers_in, ungrounded_numbers
from app.ai.prompts import render_context
from app.ai.providers.base import ChatProvider, EmbeddingProvider
from app.ai.safety import neutralise
from app.ai.schemas.agents import DescriptionDraft, ListingExtraction
from app.ai.schemas.rag import RetrievedChunk
from app.ai.tools.knowledge import retrieve_knowledge
from app.core.config import Settings
from app.core.errors import DomainError, DomainValidationError
from app.models import KnowledgeAudience, ListingType, User
from app.repositories import category_repository
from app.schemas.product import ProductCreate
from app.services import category_service, product_service, rag_service

logger = logging.getLogger("app.ai")

REFUSAL = (
    "I can't publish, activate or change listings. Review this draft, then create it "
    "with the listing form; it stays a draft until you publish it there."
)
OFF_TOPIC = "I can help you draft and improve marketplace listings. Tell me about the product you want to sell."

QUESTIONS = {
    "title": "What is the listing title (brand, model and key specifications)?",
    "description": "Please describe the item, or tell me enough about it (condition, what is included) for me to write a description.",
    "category": "Which category does it belong to? Options: {categories}.",
    "listing_type": "Is this a fixed-price listing or an auction?",
    "stock": "How many units are you selling?",
    "price": "What is the fixed price in INR?",
    "starting_price": "What is the auction starting price in INR?",
    "auction_start_at": "When should the auction start (date, time and time zone)?",
    "auction_end_at": "When should the auction end (date, time and time zone)?",
}
MONEY_FIELDS = ("price", "starting_price", "reserve_price", "buy_now_price")


@dataclass
class ListingDeps:
    session: AsyncSession
    user: User
    settings: Settings
    chat: ChatProvider
    embedder: EmbeddingProvider


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()


_LEAD = r"(?:\s*(?:is|of|at|around|about|[:=-]))*\s*$"
# A price needs a currency or price word right next to the number; a quantity needs a
# quantity word. Any other number in the message (16 GB, a model number) is no evidence.
MONEY_BEFORE = re.compile(
    r"(?:₹|\brs\b\.?|\binr\b|\brupees?\b|\bprices?\b|\bpriced\b|\bstart(?:s|ing)?\b"
    r"(?:\s+(?:price|bid))?|\breserve\b(?:\s+price)?|\bbuy[\s-]?now\b(?:\s+price)?)"
    + _LEAD,
    re.IGNORECASE,
)
MONEY_AFTER = re.compile(r"\s*(?:₹|rs\b|inr\b|rupees?\b|/-)", re.IGNORECASE)
QUANTITY_BEFORE = re.compile(
    r"\b(?:stock|quantity|qty|available|units?)\b" + _LEAD, re.IGNORECASE
)
QUANTITY_AFTER = re.compile(
    r"\s*(?:x\s*)?(?:units?|pieces?|pcs|items?|nos|available|in stock)\b", re.IGNORECASE
)


def _stated_with_cue(
    value: float, corpus: str, before: re.Pattern[str], after: re.Pattern[str]
) -> bool:
    """Did the seller type this number next to a matching cue (₹16,000, 2 units)?"""
    wanted = (
        f"{value:f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)
    )
    return any(
        number == wanted
        and (
            before.search(corpus[max(0, start - 25) : start])
            or after.match(corpus, end)
        )
        for number, start, end in number_spans(corpus)
    )


def _money(value: float) -> str:
    return f"{Decimal(str(value)):.2f}"


def build_listing_graph(
    deps: ListingDeps, checkpointer: BaseCheckpointSaver | None
) -> CompiledStateGraph:
    settings = deps.settings

    async def start_turn(state: ListingState) -> dict[str, Any]:
        return {
            "extraction": None, "knowledge": [], "answer": None, "missing": [],
            "errors": [], "notes": [], "reply": None,
        }  # fmt: skip

    async def extract(state: ListingState) -> dict[str, Any]:
        categories = [c.name for c in await category_service.list_public(deps.session)]
        system = LISTING_EXTRACT_SYSTEM.format(
            categories="\n".join(categories) or "(none)",
            draft=neutralise(json.dumps(state.get("draft") or {}, ensure_ascii=False)),
        )
        messages = [
            SystemMessage(system),
            *history(state, settings.agent_history_messages),
            HumanMessage(
                f"<user_message>\n{neutralise(latest_user_text(state))}\n</user_message>"
            ),
        ]
        result = await deps.chat.generate_structured(messages, ListingExtraction)
        return {"extraction": result.model_dump()}

    async def merge(state: ListingState) -> dict[str, Any]:
        found = state["extraction"]
        draft = dict(state.get("draft") or {})
        notes: list[str] = []
        corpus = "\n".join(user_texts(state["messages"]))
        squashed = _squash(corpus)

        def keep(field: str, value: Any) -> None:
            draft[field] = value

        if found["title"]:
            if ungrounded_numbers(found["title"], [corpus], min_digits=1):
                notes.append(
                    "I did not use the suggested title because it contained figures you did not state."
                )
            else:
                keep("title", found["title"].strip())
        if found["seller_description"]:
            keep("description", found["seller_description"].strip())
        if found["listing_type"]:
            keep("listing_type", found["listing_type"])
        if found["stock"] is not None:
            if _stated_with_cue(
                found["stock"], corpus, QUANTITY_BEFORE, QUANTITY_AFTER
            ):
                keep("stock", int(found["stock"]))
            else:
                notes.append(
                    "I ignored the stock quantity because you did not state it (for example '2 units')."
                )
        for field in MONEY_FIELDS:
            value = found[field]
            if value is None:
                continue
            if _stated_with_cue(value, corpus, MONEY_BEFORE, MONEY_AFTER):
                keep(field, _money(value))
            else:
                notes.append(
                    f"I ignored {field.replace('_', ' ')} because you did not state it as an amount (for example 'Rs 16,000')."
                )
        for field in ("auction_start_at", "auction_end_at"):
            if found[field]:
                try:
                    parsed = datetime.fromisoformat(found[field])
                    if parsed.tzinfo is None:
                        raise ValueError
                    keep(field, parsed.isoformat())
                except ValueError:
                    notes.append(
                        f"I could not read the {field.replace('_', ' ')}; please give a full date, time and time zone."
                    )
        specs = dict(draft.get("specifications") or {})
        for spec in found["specifications"]:
            value = spec["value"].strip()
            digits_ok = numbers_in(value) <= numbers_in(corpus)
            if digits_ok and _squash(value) in squashed:
                specs[spec["name"].strip()] = value
            else:
                notes.append(
                    f"I left out '{spec['name']}: {value}' because you did not state it. Tell me the exact value to add it."
                )
        draft["specifications"] = specs
        errors: list[str] = []
        if found["category_name"]:
            category = await category_repository.get_by_name_ci(
                deps.session, found["category_name"]
            )
            if category is None or not category.is_active:
                names = ", ".join(
                    c.name for c in await category_service.list_public(deps.session)
                )
                errors.append(
                    f"Category '{found['category_name']}' does not exist. Available: {names}."
                )
            else:
                keep("category_name", category.name)
                keep("category_id", str(category.id))
        return {"draft": draft, "notes": notes, "errors": errors}

    def route_after_merge(state: ListingState) -> str:
        intent = state["extraction"]["intent"]
        if intent == "QUESTION":
            return "question"
        return "guidelines" if intent in ("DRAFT", "IMPROVE_DESCRIPTION") else "respond"

    async def question(state: ListingState) -> dict[str, Any]:
        text = state["extraction"].get("question") or latest_user_text(state)
        answer = await rag_service.answer_question(
            deps.session, deps.chat, deps.embedder, settings,
            question=text, audience=KnowledgeAudience.SELLER,
        )  # fmt: skip
        return {"answer": answer.model_dump(mode="json")}

    async def guidelines(state: ListingState) -> dict[str, Any]:
        draft = state.get("draft") or {}
        topic = " ".join(filter(None, [draft.get("title"), draft.get("category_name")]))
        if not topic:
            return {"knowledge": []}
        try:
            chunks = await retrieve_knowledge(
                deps.session, deps.embedder, settings, KnowledgeAudience.SELLER,
                f"{topic} listing guidelines and description standards",
            )  # fmt: skip
        except DomainError as error:  # guidelines are helpful, not required
            logger.warning(
                "agent guidelines lookup failed kind=%s", type(error).__name__
            )
            return {
                "knowledge": [],
                "notes": [
                    *state.get("notes", []),
                    "Seller guidelines were unavailable.",
                ],
            }
        return {"knowledge": [c.model_dump(mode="json") for c in chunks]}

    def route_after_guidelines(state: ListingState) -> str:
        draft = state.get("draft") or {}
        improving = state["extraction"]["intent"] == "IMPROVE_DESCRIPTION"
        has_basis = bool(
            draft.get("title")
            and (draft.get("category_name") or draft.get("description"))
        )
        if improving and has_basis:
            return "write"
        return "write" if has_basis and not draft.get("description") else "validate"

    async def write(state: ListingState) -> dict[str, Any]:
        draft = dict(state.get("draft") or {})
        facts = {
            k: draft[k]
            for k in ("title", "category_name", "listing_type", "specifications")
            if draft.get(k)
        }
        chunks = [RetrievedChunk.model_validate(c) for c in state.get("knowledge", [])]
        context, _ = render_context(chunks, settings.ai_max_context_chars)
        seller_text = neutralise("\n".join(user_texts(state["messages"])))
        prompt = (
            f"<facts>\n{neutralise(json.dumps(facts, ensure_ascii=False))}\n</facts>\n\n"
            f"<seller_text>\n{seller_text}\n</seller_text>\n\n"
            f"<existing_description>\n{neutralise(draft.get('description') or '(none)')}\n</existing_description>\n\n"
            f"<guidelines>\n{context or '(none)'}\n</guidelines>"
        )
        result = await deps.chat.generate_structured(
            [SystemMessage(LISTING_WRITE_SYSTEM), HumanMessage(prompt)],
            DescriptionDraft,
        )
        notes = list(state.get("notes", []))
        corpus = [seller_text, json.dumps(facts), draft.get("description") or ""]
        if ungrounded_numbers(result.description, corpus, min_digits=1):
            notes.append(
                "I did not use the generated description because it contained figures you did not state."
            )
            return {"notes": notes}
        draft["description"] = result.description.strip()
        return {"draft": draft, "notes": notes}

    async def validate(state: ListingState) -> dict[str, Any]:
        draft = state.get("draft") or {}
        errors = list(state.get("errors", []))
        missing: list[str] = []
        for field in ("title", "description", "listing_type", "stock"):
            if draft.get(field) in (None, ""):
                missing.append(field)
        if not draft.get("category_id"):
            missing.append("category")
        if draft.get("listing_type") == "FIXED_PRICE" and not draft.get("price"):
            missing.append("price")
        if draft.get("listing_type") == "AUCTION":
            missing += [
                f
                for f in ("starting_price", "auction_start_at", "auction_end_at")
                if not draft.get(f)
            ]
        if not missing:
            try:
                data = ProductCreate.model_validate(
                    {
                        "title": draft["title"],
                        "description": draft["description"],
                        "category_id": draft["category_id"],
                        "specifications": draft.get("specifications") or None,
                        "listing_type": draft["listing_type"],
                        "price": draft.get("price"),
                        "starting_price": draft.get("starting_price"),
                        "reserve_price": draft.get("reserve_price"),
                        "buy_now_price": draft.get("buy_now_price"),
                        "stock": draft["stock"],
                        "auction_start_at": draft.get("auction_start_at"),
                        "auction_end_at": draft.get("auction_end_at"),
                    }
                )
                product_service.validate_listing(
                    listing_type=ListingType(data.listing_type), price=data.price,
                    starting_price=data.starting_price, reserve_price=data.reserve_price,
                    buy_now_price=data.buy_now_price, auction_start_at=data.auction_start_at,
                    auction_end_at=data.auction_end_at,
                )  # fmt: skip
            except ValidationError as error:
                errors += [
                    f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
                    for e in error.errors()
                ]
            except (DomainValidationError, InvalidOperation) as error:
                errors.append(getattr(error, "detail", "Invalid number in the draft"))
        return {"missing": missing, "errors": errors}

    async def respond(state: ListingState) -> dict[str, Any]:
        intent = state["extraction"]["intent"]
        notes, errors, missing = (
            state.get("notes", []),
            state.get("errors", []),
            state.get("missing", []),
        )
        answer = state.get("answer")
        if intent == "ACTION_REQUEST":
            message = REFUSAL
        elif intent == "OFF_TOPIC":
            message = OFF_TOPIC
        elif intent == "QUESTION" and answer:
            message = answer["answer"]
        else:
            categories = ", ".join(
                c.name for c in await category_service.list_public(deps.session)
            )
            parts = ["I've updated your draft."]
            if notes:
                parts.append("Notes:\n" + "\n".join(f"- {n}" for n in notes))
            if errors:
                parts.append("Please fix:\n" + "\n".join(f"- {e}" for e in errors))
            if missing:
                parts.append(
                    "I still need:\n"
                    + "\n".join(
                        f"- {QUESTIONS[m].format(categories=categories)}"
                        for m in missing
                    )
                )
            if not errors and not missing:
                parts.append(
                    "The draft is complete and passes the marketplace validation rules. Review it, then create the listing with the listing form; it is not published."
                )
            message = "\n\n".join(parts)
        return {
            "messages": [AIMessage(message)],
            "reply": {"message": message, "intent": intent},
        }

    graph = StateGraph(ListingState)
    for name, node in (
        ("start_turn", start_turn), ("extract", extract), ("merge", merge),
        ("question", question), ("guidelines", guidelines), ("write", write),
        ("validate", validate), ("respond", respond),
    ):  # fmt: skip
        graph.add_node(name, node)
    graph.add_edge(START, "start_turn")
    graph.add_edge("start_turn", "extract")
    graph.add_edge("extract", "merge")
    graph.add_conditional_edges(
        "merge", route_after_merge, ["question", "guidelines", "respond"]
    )
    graph.add_edge("question", "respond")
    graph.add_conditional_edges(
        "guidelines", route_after_guidelines, ["write", "validate"]
    )
    graph.add_edge("write", "validate")
    graph.add_edge("validate", "respond")
    graph.add_edge("respond", END)
    return graph.compile(checkpointer=checkpointer)
