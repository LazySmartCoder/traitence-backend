from __future__ import annotations

import json
import logging
import re

import requests
from django.conf import settings
from django.db import transaction
from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .chat_context import (
    _profile_for,
    build_catalog,
    build_chat_messages,
    build_final_messages,
    build_planning_messages,
    resolve_module,
)
from .chat_tools import execute_tool, parse_tool_request
from .llm import chat_completion, stream_chat_completion
from .models import ChatMessage, ChatSession

logger = logging.getLogger(__name__)


def _ollama_reply(messages: list[dict]) -> str:
    content = chat_completion(messages, timeout=180, reasoning_effort="low").strip()
    if not content:
        raise ValueError("Model returned an empty response.")
    return content


MAX_TOOL_ROUNDS = 4

# Short acknowledgements never need a data lookup: the fallback answer already carries the
# active module's data, so skipping the planning call here just avoids a wasted model round.
_ACK_ONLY_MESSAGES = frozenset(
    {
        "hi",
        "hello",
        "hey",
        "hi there",
        "hello there",
        "thanks",
        "thank you",
        "thank you so much",
        "thanks a lot",
        "ok",
        "okay",
        "k",
        "got it",
        "cool",
        "great",
        "nice",
        "sounds good",
        "awesome",
        "perfect",
        "yes",
        "no",
        "yeah",
        "nope",
        "bye",
        "goodbye",
        "see you",
        "hmm",
        "alright",
        "sure",
    }
)


def _should_skip_planning(content: str) -> bool:
    normalized = " ".join(re.sub(r"[^a-z0-9 ]", " ", content.lower()).split())
    return len(normalized) <= 20 and normalized in _ACK_ONLY_MESSAGES


def _tool_plan(messages: list[dict]) -> str:
    return chat_completion(
        messages,
        timeout=60,
        json_mode=True,
        max_tokens=120,
        reasoning_effort="low",
    )


def _resolve_tool_results(user, session: ChatSession, content: str, active_module: str | None) -> list[dict]:
    """Let the model ask for the user's data, then fetch it securely on the backend."""
    if _should_skip_planning(content):
        return []

    profile = _profile_for(user)
    if not build_catalog(profile).get("completed_assessments"):
        return []

    messages = build_planning_messages(user, session, content, active_module)
    results: list[dict] = []
    for _ in range(MAX_TOOL_ROUNDS):
        try:
            raw = _tool_plan(messages)
        except Exception:
            logger.exception("TraitenceAI tool planning failed")
            break
        request = parse_tool_request(raw)
        if request is None or request.get("tool") == "final":
            break
        tool = request["tool"]
        result = execute_tool(tool, request, profile)
        results.append(
            {
                "tool": tool,
                "arguments": {key: value for key, value in request.items() if key != "tool"},
                "result": result,
            }
        )
        messages.append({"role": "assistant", "content": raw})
        messages.append(
            {
                "role": "user",
                "content": (
                    "TOOL RESULT:\n"
                    + json.dumps(result, ensure_ascii=False)
                    + '\nIf you need more data, reply with one JSON tool request; otherwise '
                    'reply with ONLY {"tool": "final"}.'
                ),
            }
        )
    return results


def _iso(value):
    return value.isoformat() if value else None


def _message_payload(message: ChatMessage) -> dict:
    return {
        "id": str(message.pk),
        "role": message.role,
        "content": message.content,
        "created_at": _iso(message.created_at),
    }


def _session_payload(session: ChatSession, include_messages: bool = True) -> dict:
    payload = {
        "id": str(session.pk),
        "title": session.title or "New chat",
        "module_code": session.module_code or None,
        "created_at": _iso(session.created_at),
        "updated_at": _iso(session.updated_at),
    }
    if include_messages:
        payload["messages"] = [_message_payload(m) for m in session.messages.all()]
    return payload


def _get_session(user, session_id: int) -> ChatSession | None:
    return ChatSession.objects.filter(pk=session_id, user=user).first()


@api_view(["GET", "POST"])
def chat_sessions(request):
    if request.method == "GET":
        sessions = ChatSession.objects.filter(user=request.user).prefetch_related("messages")
        return Response({"sessions": [_session_payload(session) for session in sessions]})

    title = str(request.data.get("title") or "").strip()[:200]
    session = ChatSession.objects.create(user=request.user, title=title)
    return Response(_session_payload(session), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH", "DELETE"])
def chat_session_detail(request, session_id: int):
    session = _get_session(request.user, session_id)
    if session is None:
        return Response({"detail": "Chat not found."}, status=status.HTTP_404_NOT_FOUND)

    if request.method == "GET":
        return Response(_session_payload(session))

    if request.method == "DELETE":
        session.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    title = str(request.data.get("title") or "").strip()[:200]
    if title:
        session.title = title
        session.save(update_fields=["title", "updated_at"])
    return Response(_session_payload(session))


@api_view(["POST"])
def chat_send(request, session_id: int):
    session = _get_session(request.user, session_id)
    if session is None:
        return Response({"detail": "Chat not found."}, status=status.HTTP_404_NOT_FOUND)

    content = str(request.data.get("content") or "").strip()
    if not content:
        return Response({"detail": "Write a message first."}, status=status.HTTP_400_BAD_REQUEST)

    active_module = resolve_module(session.module_code or None, content)
    tool_results = _resolve_tool_results(request.user, session, content, active_module)
    if tool_results:
        messages = build_final_messages(request.user, session, content, active_module, tool_results)
    else:
        messages, active_module = build_chat_messages(request.user, session, content)

    try:
        reply = _ollama_reply(messages)
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None
        if status_code == 429:
            logger.warning("TraitenceAI rate limited (429)")
            return Response(
                {"detail": "TraitenceAI is busy right now (rate limit reached). Please wait a moment and try again."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        logger.exception("TraitenceAI request failed")
        return Response(
            {"detail": "TraitenceAI is unavailable right now. Please try again."},
            status=status.HTTP_502_BAD_GATEWAY,
        )
    except Exception:
        logger.exception("TraitenceAI request failed")
        return Response(
            {"detail": "TraitenceAI is unavailable right now. Please try again."},
            status=status.HTTP_502_BAD_GATEWAY,
        )

    with transaction.atomic():
        user_message = ChatMessage.objects.create(session=session, role=ChatMessage.Role.USER, content=content)
        assistant_message = ChatMessage.objects.create(
            session=session, role=ChatMessage.Role.ASSISTANT, content=reply
        )
        if not session.title:
            session.title = content.splitlines()[0][:60]
        session.module_code = active_module or ""
        session.save()

    return Response(
        {
            "user_message": _message_payload(user_message),
            "assistant_message": _message_payload(assistant_message),
            "session": _session_payload(session, include_messages=False),
        },
        status=status.HTTP_201_CREATED,
    )


def _stream_reply(messages: list[dict], session_id: int, user_id: int, content: str, module_code: str | None):
    reply_parts: list[str] = []

    try:
        for chunk in stream_chat_completion(messages, timeout=(10, 300), reasoning_effort="low"):
            if chunk:
                reply_parts.append(chunk)
                yield json.dumps({"type": "chunk", "content": chunk}, ensure_ascii=False) + "\n"
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None
        if status_code == 429:
            logger.warning("TraitenceAI stream rate limited (429)")
            yield json.dumps(
                {"type": "error", "detail": "TraitenceAI is busy right now (rate limit reached). Please wait a moment and try again."},
                ensure_ascii=False,
            ) + "\n"
            return
        logger.exception("TraitenceAI stream failed")
        yield json.dumps(
            {"type": "error", "detail": "TraitenceAI is unavailable right now. Please try again."},
            ensure_ascii=False,
        ) + "\n"
        return
    except Exception:
        logger.exception("TraitenceAI stream failed")
        yield json.dumps(
            {"type": "error", "detail": "TraitenceAI is unavailable right now. Please try again."},
            ensure_ascii=False,
        ) + "\n"
        return

    reply = "".join(reply_parts).strip()
    if not reply:
        yield json.dumps(
            {"type": "error", "detail": "TraitenceAI returned an empty response. Please try again."},
            ensure_ascii=False,
        ) + "\n"
        return

    try:
        session = None
        user_message = None
        assistant_message = None
        with transaction.atomic():
            session = ChatSession.objects.filter(pk=session_id, user_id=user_id).first()
            if session is not None:
                user_message = ChatMessage.objects.create(
                    session=session, role=ChatMessage.Role.USER, content=content
                )
                assistant_message = ChatMessage.objects.create(
                    session=session, role=ChatMessage.Role.ASSISTANT, content=reply
                )
                if not session.title:
                    session.title = content.splitlines()[0][:60]
                session.module_code = module_code or ""
                session.save()
    except Exception:
        logger.exception("Could not save TraitenceAI chat")
        yield json.dumps({"type": "error", "detail": "Could not save the conversation."}, ensure_ascii=False) + "\n"
        return

    if session is None or user_message is None or assistant_message is None:
        yield json.dumps({"type": "error", "detail": "Chat not found."}, ensure_ascii=False) + "\n"
        return

    yield json.dumps(
        {
            "type": "done",
            "user_message": _message_payload(user_message),
            "assistant_message": _message_payload(assistant_message),
            "session": _session_payload(session, include_messages=False),
        },
        ensure_ascii=False,
    ) + "\n"


@csrf_exempt
@require_POST
def chat_send_stream(request, session_id: int):
    if not request.user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=401)

    session = _get_session(request.user, session_id)
    if session is None:
        return JsonResponse({"detail": "Chat not found."}, status=404)

    try:
        data = json.loads(request.body or b"{}")
    except (ValueError, TypeError):
        data = {}

    content = str(data.get("content") or "").strip()
    if not content:
        return JsonResponse({"detail": "Write a message first."}, status=400)

    active_module = resolve_module(session.module_code or None, content)
    tool_results = _resolve_tool_results(request.user, session, content, active_module)
    if tool_results:
        messages = build_final_messages(request.user, session, content, active_module, tool_results)
    else:
        messages, active_module = build_chat_messages(request.user, session, content)

    response = StreamingHttpResponse(
        _stream_reply(messages, session.pk, request.user.pk, content, active_module),
        content_type="application/x-ndjson",
    )
    response["Cache-Control"] = "no-cache, no-transform"
    response["X-Accel-Buffering"] = "no"
    return response
