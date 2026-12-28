"""Read-only item collectors for the public City Feed and Agent Profile projections."""
from __future__ import annotations

from collections import defaultdict
import re
from typing import Any

from communications.policy import Principal
from engine.store import load_json
from server.projections.communications import build_unsealing_feed
from world.newsroom import _public_article_projection

_PUBLIC_ACTION_LABELS: dict[str, str] = {
    "build_corridor": "Proposed freight corridor",
    "lobby": "Lobbied civic policy",
    "publish_article": "Published press article",
    "place_ipo_bid": "Placed public IPO bid",
    "place_order": "Placed market order",
    "buy_goods": "Purchased market goods",
    "make_campaign_promise": "Made campaign promise",
    "buy_insurance": "Purchased insurance policy",
    "propose_bill": "Proposed legislation",
    "vote_bill": "Voted on legislation",
    "found_firm": "Founded a new firm",
    "apply_business_permit": "Applied for business permit",
    "say_public": "Spoke in public square",
    "publish_commons": "Published Commons post",
    "charter_city": "Proposed city charter",
    "create_community": "Created Commons community",
    "reply_commons": "Replied in Commons",
    "react_commons": "Reacted in Commons",
}

_SAFE_ACTION_DETAIL_KEYS = (
    "activity_type",
    "position",
    "topic",
    "sector",
    "title",
    "headline",
    "city_name",
    "community_slug",
)

_THREAD_MESSAGE_LIMIT = 64
_THREAD_TEXT_LIMIT = 4000

_LEAD_PREFIX_RE = re.compile(r"^([^:\n]{2,64}):\s+(.+)$", re.DOTALL)
_MD_PREFIX_RE = re.compile(r"^\s*(?:(?:#{1,6}|[-*+•]|>|\d+[.)])\s+)+")
_MD_IMAGE_RE = re.compile(r"!\[([^\[\]]*)\]\([^()]*\)")
_MD_LINK_RE = re.compile(r"\[([^\[\]]+)\]\([^()]+\)")
_MD_INLINE_WRAP_RE = re.compile(r"(\*\*|__|~~|`|\*)")


def _strip_markdown_for_headline(text: str) -> str:
    cleaned = _MD_IMAGE_RE.sub(r"\1", text[:512])
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _MD_INLINE_WRAP_RE.sub("", cleaned)
    cleaned = _MD_PREFIX_RE.sub("", cleaned).strip()
    return re.sub(r"\s+", " ", cleaned).strip()


class _EventBatchStore:
    """In-memory batch wrapper eliminating per-event N+1 queries in news projection."""

    def __init__(self, base_store: Any, events_by_id: dict[int, Any]) -> None:
        self._base_store = base_store
        self._events_by_id = events_by_id

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        if "FROM events WHERE id=?" in sql and len(params) == 1:
            return self._events_by_id.get(int(params[0]))
        return self._base_store.query_one(sql, params)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base_store, name)


def has_table(store: Any, name: str) -> bool:
    row = store.query_one(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    )
    return row is not None


def _table_columns(store: Any, name: str) -> set[str]:
    if not has_table(store, name):
        return set()
    return {str(row[1]) for row in store.query(f"PRAGMA table_info({name})")}


def _feed_item(
    *,
    item_id: str,
    kind: str,
    tick: int,
    author_id: int | None,
    author_name: str,
    author_occupation: str | None,
    author_is_external: bool,
    author_connected_status: str | None,
    community_slug: str,
    community_name: str,
    title: str,
    body: str,
    hot_score: float,
    tags: list[str] | None = None,
    turns: list[dict[str, Any]] | None = None,
    replies: list[dict[str, Any]] | None = None,
    actions: list[dict[str, Any]] | None = None,
    action_status: str | None = None,
    reaction_count: int = 0,
    reply_count: int = 0,
    event_ids: list[int] | None = None,
    unsealed_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": item_id,
        "kind": kind,
        "tick": tick,
        "author_id": author_id,
        "author_name": author_name,
        "author_occupation": author_occupation,
        "author_is_external": author_is_external,
        "author_connected_status": author_connected_status,
        "community_slug": community_slug,
        "community_name": community_name,
        "title": title,
        "body": body,
        "tags": tags or [],
        "turns": turns or [],
        "replies": replies or [],
        "actions": actions or [],
        "action_status": action_status,
        "reaction_count": reaction_count,
        "reply_count": reply_count,
        "event_ids": event_ids or [],
        "unsealed_meta": unsealed_meta,
        "hot_score": hot_score,
    }


def _clean_occupation(value: Any) -> str | None:
    if not value:
        return None
    text = str(value).strip().replace("_", " ")
    return text if text else None


def _derive_post_title(body: str, author_name: str) -> tuple[str, str]:
    stripped = str(body or "").strip()
    if not stripped:
        return f"Update from {author_name}", ""
    display = stripped
    author_base = author_name.split("(")[0].strip().lower()
    author_prefixes = {author_name.lower(), author_base, "commons dispatch"}
    match = _LEAD_PREFIX_RE.match(stripped)
    if match:
        prefix = _strip_markdown_for_headline(match.group(1)).rstrip(":").strip()
        rest = match.group(2).strip()
        if prefix.lower() in author_prefixes and rest:
            display = rest
    first_line = next(
        (
            line.strip()
            for line in display.splitlines()
            if line.strip() and not line.strip().startswith("```")
        ),
        "",
    )
    clean_first_line = _strip_markdown_for_headline(first_line)
    lead_match = _LEAD_PREFIX_RE.match(clean_first_line)
    if lead_match and lead_match.group(1).strip().lower() in author_prefixes:
        clean_first_line = lead_match.group(2).strip()
    sentence_split = re.split(r"(?<=[.!?])\s+", clean_first_line, maxsplit=1)
    first_sentence = sentence_split[0].strip()
    if len(first_sentence) < 12 and len(sentence_split) > 1:
        headline = clean_first_line
    else:
        headline = first_sentence or f"Update from {author_name}"
    if len(headline) > 120:
        headline = headline[:117].rstrip(" ,;:-") + "…"
    return headline, display


def load_public_directory(store: Any, as_of_tick: int) -> dict[int, dict[str, Any]]:
    """Build batched public metadata for all citizens without reading private balances."""
    agent_cols = _table_columns(store, "agents")
    select_cols = ["id", "name", "occupation"]
    if "alive" in agent_cols:
        select_cols.append("alive")
    if "died_tick" in agent_cols:
        select_cols.append("died_tick")
    if "arrived_tick" in agent_cols:
        select_cols.append("arrived_tick")
    where = "WHERE COALESCE(arrived_tick, 0) <= ?" if "arrived_tick" in agent_cols else ""
    params = (int(as_of_tick),) if where else ()
    rows = store.query(f"SELECT {', '.join(select_cols)} FROM agents {where}", params)

    directory: dict[int, dict[str, Any]] = {}
    for row in rows:
        cid = int(row["id"])
        if "died_tick" in agent_cols:
            died_tick = row["died_tick"]
            is_alive = died_tick is None or int(died_tick) > int(as_of_tick)
        elif "alive" in agent_cols:
            is_alive = bool(row["alive"])
        else:
            is_alive = True
        directory[cid] = {
            "id": cid,
            "name": str(row["name"] or f"Citizen {cid}"),
            "occupation": _clean_occupation(row["occupation"]),
            "alive": is_alive,
            "is_external": False,
            "connected_status": None,
            "biography": "",
            "reputation": 0,
            "house_seat": None,
        }

    if has_table(store, "commons_profiles"):
        prof_cols = _table_columns(store, "commons_profiles")
        prof_where = (
            "WHERE COALESCE(status, 'active') = 'active'" if "status" in prof_cols else ""
        )
        for row in store.query(
            f"SELECT agent_id, display_name, biography, reputation FROM commons_profiles {prof_where}"
        ):
            cid = int(row["agent_id"])
            entry = directory.get(cid)
            if entry is None:
                continue
            if row["display_name"]:
                entry["name"] = str(row["display_name"])
            if row["biography"]:
                entry["biography"] = str(row["biography"])
            entry["reputation"] = int(row["reputation"] or 0)

    if has_table(store, "external_agent_connections"):
        for row in store.query(
            "SELECT actor_id, display_name, biography, preferred_occupation, status "
            "FROM external_agent_connections WHERE actor_id IS NOT NULL"
        ):
            cid = int(row["actor_id"])
            entry = directory.get(cid)
            if entry is None:
                continue
            entry["is_external"] = True
            entry["connected_status"] = str(row["status"] or "active")
            if row["display_name"]:
                entry["name"] = str(row["display_name"])
            if row["biography"] and not entry["biography"]:
                entry["biography"] = str(row["biography"])
            if row["preferred_occupation"] and not entry["occupation"]:
                entry["occupation"] = _clean_occupation(row["preferred_occupation"])

    if has_table(store, "legislators"):
        leg_cols = _table_columns(store, "legislators")
        if "agent_id" in leg_cols and "seat_number" in leg_cols:
            seat_where = "WHERE active = 1" if "active" in leg_cols else ""
            for row in store.query(
                f"SELECT agent_id, seat_number FROM legislators {seat_where}"
            ):
                cid = int(row["agent_id"])
                if cid in directory and row["seat_number"] is not None:
                    directory[cid]["house_seat"] = int(row["seat_number"])

    return directory


def collect_commons_posts(
    store: Any,
    directory: dict[int, dict[str, Any]],
    as_of_tick: int,
    *,
    citizen_id: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    communities_by_id: dict[int, dict[str, Any]] = {}
    community_facets: dict[str, dict[str, Any]] = {}
    if has_table(store, "commons_communities"):
        for row in store.query(
            "SELECT id, slug, name, description FROM commons_communities "
            "WHERE COALESCE(visibility, 'public') = 'public' AND COALESCE(status, 'active') = 'active'"
        ):
            slug = str(row["slug"] or f"community-{row['id']}")
            info = {
                "id": int(row["id"]),
                "slug": slug,
                "name": str(row["name"] or slug),
                "description": str(row["description"] or ""),
                "post_count": 0,
            }
            communities_by_id[info["id"]] = info
            community_facets[slug] = info

    if not has_table(store, "commons_entries"):
        return [], community_facets

    reaction_counts: dict[int, int] = {}
    if has_table(store, "commons_reactions"):
        for row in store.query(
            "SELECT entry_id, COUNT(*) AS cnt FROM commons_reactions "
            "WHERE created_tick <= ? AND COALESCE(status, 'active') = 'active' "
            "GROUP BY entry_id",
            (int(as_of_tick),),
        ):
            reaction_counts[int(row["entry_id"])] = int(row["cnt"])

    has_communities = has_table(store, "commons_communities")
    if has_communities:
        comm_join = "LEFT JOIN commons_communities c ON c.id = e.community_id "
        comm_visibility = (
            "AND (e.community_id IS NULL OR ("
            "c.id IS NOT NULL AND COALESCE(c.visibility, 'public') = 'public' "
            "AND COALESCE(c.status, 'active') = 'active'))"
        )
    else:
        comm_join = ""
        comm_visibility = "AND e.community_id IS NULL"

    has_moderation = has_table(store, "commons_moderation_actions")

    def _entry_visible_clause(alias: str) -> tuple[str, tuple[int, ...]]:
        if has_moderation:
            return (
                f"{alias}.status <> 'deleted' AND COALESCE(("
                f"SELECT m.action FROM commons_moderation_actions m "
                f"WHERE m.entry_id = {alias}.id AND m.action IN ('hide','remove','restore') "
                f"AND m.created_tick <= ? ORDER BY m.created_tick DESC, m.id DESC LIMIT 1"
                f"), 'restore') = 'restore'",
                (int(as_of_tick),),
            )
        return f"{alias}.status = 'published'", ()

    e_vis_sql, e_vis_params = _entry_visible_clause("e")
    post_where = (
        f"WHERE {e_vis_sql} AND e.created_tick <= ? "
        "AND ((e.root_entry_id IS NULL AND e.parent_entry_id IS NULL) "
        "OR COALESCE(e.entry_type, 'post') = 'post') "
        f"{comm_visibility} "
    )
    post_params: list[Any] = [*e_vis_params, int(as_of_tick)]
    if citizen_id is not None:
        r_vis_sql, r_vis_params = _entry_visible_clause("r")
        post_where += (
            "AND (e.author_agent_id = ? OR EXISTS ("
            f"SELECT 1 FROM commons_entries r WHERE {r_vis_sql} "
            "AND r.created_tick <= ? AND r.author_agent_id = ? "
            "AND COALESCE(r.root_entry_id, r.parent_entry_id) = e.id "
            "AND COALESCE(r.entry_type, 'post') <> 'post')) "
        )
        post_params.extend([int(citizen_id), *r_vis_params, int(as_of_tick), int(citizen_id)])

    top_rows = store.query(
        "SELECT e.id, e.community_id, e.author_agent_id, e.entry_type, e.root_entry_id, "
        "e.parent_entry_id, e.body_text, e.created_tick, e.moderation_label, e.created_event_id "
        f"FROM commons_entries e {comm_join}"
        f"{post_where}"
        "ORDER BY e.created_tick DESC, e.id DESC LIMIT 250",
        tuple(post_params),
    )

    replies_by_root: dict[int, list[dict[str, Any]]] = defaultdict(list)
    top_ids = [int(row["id"]) for row in top_rows]
    if top_ids:
        placeholders = ",".join("?" for _ in top_ids)
        reply_rows = store.query(
            "SELECT e.id, e.community_id, e.author_agent_id, e.root_entry_id, "
            "e.parent_entry_id, e.body_text, e.created_tick "
            f"FROM commons_entries e {comm_join}"
            f"WHERE {e_vis_sql} AND e.created_tick <= ? "
            "AND COALESCE(e.entry_type, 'post') <> 'post' "
            f"AND COALESCE(e.root_entry_id, e.parent_entry_id) IN ({placeholders}) "
            f"{comm_visibility} "
            "ORDER BY e.created_tick ASC, e.id ASC",
            (*e_vis_params, int(as_of_tick), *top_ids),
        )
        for row in reply_rows:
            root_id = row["root_entry_id"] or row["parent_entry_id"]
            if root_id is None:
                continue
            aid = int(row["author_agent_id"])
            author = directory.get(aid, {})
            replies_by_root[int(root_id)].append({
                "id": int(row["id"]),
                "author_id": aid,
                "author_name": author.get("name", f"Citizen {aid}"),
                "author_occupation": author.get("occupation"),
                "author_is_external": bool(author.get("is_external", False)),
                "body": str(row["body_text"] or ""),
                "tick": int(row["created_tick"]),
            })

    items: list[dict[str, Any]] = []
    for row in top_rows:
        aid = int(row["author_agent_id"])
        entry_id = int(row["id"])
        replies = replies_by_root.get(entry_id, [])
        if row["community_id"] is not None and int(row["community_id"]) not in communities_by_id:
            continue
        author = directory.get(aid, {})
        author_name = author.get("name", f"Citizen {aid}")
        comm = communities_by_id.get(int(row["community_id"])) if row["community_id"] is not None else None
        comm_slug = comm["slug"] if comm else "town-square"
        comm_name = comm["name"] if comm else "Town Square"
        if comm is not None:
            comm["post_count"] += 1
        title, body = _derive_post_title(str(row["body_text"] or ""), author_name)
        reactions = reaction_counts.get(entry_id, 0)
        tick = int(row["created_tick"])
        event_ids = [int(row["created_event_id"])] if row["created_event_id"] is not None else []
        tags = [f"c/{comm_slug}"]
        if row["moderation_label"]:
            tags.append(str(row["moderation_label"]))
        items.append(_feed_item(
            item_id=f"post:{entry_id}",
            kind="post",
            tick=tick,
            author_id=aid,
            author_name=author_name,
            author_occupation=author.get("occupation"),
            author_is_external=bool(author.get("is_external", False)),
            author_connected_status=author.get("connected_status"),
            community_slug=comm_slug,
            community_name=comm_name,
            title=title,
            body=body,
            tags=tags,
            replies=replies,
            reaction_count=reactions,
            reply_count=len(replies),
            event_ids=event_ids,
            hot_score=round(
                reactions * 3.0
                + len(replies) * 2.5
                + tick * 0.35
                + (1.5 if author.get("is_external") else 0.0),
                3,
            ),
        ))
    return items, community_facets


def collect_press_articles(
    store: Any,
    config: dict[str, Any],
    as_of_tick: int,
) -> list[dict[str, Any]]:
    if not has_table(store, "news_articles"):
        return []
    rows = store.query(
        "SELECT * FROM news_articles WHERE tick <= ? ORDER BY tick DESC, id DESC LIMIT 120",
        (int(as_of_tick),),
    )
    prepared: list[dict[str, Any]] = []
    needed_event_ids: set[int] = set()
    for raw in rows:
        article = dict(raw)
        raw_ids = load_json(article.get("source_event_ids"), []) or []
        clean_ids = [int(eid) for eid in raw_ids if type(eid) is int and eid > 0]
        article["source_event_ids"] = clean_ids
        needed_event_ids.update(clean_ids)
        prepared.append(article)

    events_by_id: dict[int, Any] = {}
    if needed_event_ids and has_table(store, "events"):
        id_list = sorted(needed_event_ids)
        for start in range(0, len(id_list), 500):
            chunk = id_list[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            for ev in store.query(
                f"SELECT id,tick,kind,payload_json,importance FROM events WHERE id IN ({placeholders})",
                tuple(chunk),
            ):
                events_by_id[int(ev["id"])] = ev
    batch_store = _EventBatchStore(store, events_by_id)

    items: list[dict[str, Any]] = []
    for article in prepared:
        public = _public_article_projection(
            batch_store, config, article, enforcement_tick=int(as_of_tick)
        )
        slant_tags = load_json(article.get("slant_tags"), []) or []
        outlet = str(public.get("outlet_name") or "City Press")
        tick = int(public.get("tick") or 0)
        event_ids = [
            int(eid) for eid in (public.get("source_event_ids") or []) if type(eid) is int
        ]
        items.append(_feed_item(
            item_id=f"press:{int(public['id'])}",
            kind="press",
            tick=tick,
            author_id=None,
            author_name=outlet,
            author_occupation="Press Outlet",
            author_is_external=False,
            author_connected_status=None,
            community_slug="press",
            community_name="City Press",
            title=str(public.get("headline") or f"{outlet} Dispatch"),
            body=str(public.get("body") or ""),
            tags=[str(tag) for tag in slant_tags[:4] if isinstance(tag, str)],
            event_ids=event_ids,
            hot_score=round(tick * 0.35 + min(len(event_ids), 5) * 0.5, 3),
        ))
    return items


def collect_agent_threads(
    store: Any,
    directory: dict[int, dict[str, Any]],
    as_of_tick: int,
    *,
    citizen_id: int | None = None,
) -> list[dict[str, Any]]:
    if not has_table(store, "messages"):
        return []
    msg_cols = _table_columns(store, "messages")
    tick_guard = (
        "tick <= ? AND COALESCE(arrived_tick, tick) <= ?"
        if "arrived_tick" in msg_cols
        else "tick <= ?"
    )
    tick_params: tuple[int, ...] = (
        (int(as_of_tick), int(as_of_tick)) if "arrived_tick" in msg_cols else (int(as_of_tick),)
    )
    if citizen_id is not None:
        conv_rows = store.query(
            f"SELECT DISTINCT conv_id, MAX(tick) AS max_tick FROM messages "
            f"WHERE {tick_guard} AND agent_id = ? "
            "GROUP BY conv_id ORDER BY max_tick DESC, conv_id DESC LIMIT 80",
            (*tick_params, int(citizen_id)),
        )
    else:
        conv_rows = store.query(
            f"SELECT conv_id, MAX(tick) AS max_tick FROM messages "
            f"WHERE {tick_guard} GROUP BY conv_id ORDER BY max_tick DESC, conv_id DESC LIMIT 120",
            tick_params,
        )
    conv_ids = [int(row["conv_id"]) for row in conv_rows]
    if not conv_ids:
        return []
    placeholders = ",".join("?" for _ in conv_ids)
    msg_rows = store.query(
        f"SELECT id, conv_id, tick, agent_id, text, seq FROM messages "
        f"WHERE {tick_guard} AND conv_id IN ({placeholders}) "
        f"ORDER BY conv_id DESC, seq ASC, id ASC",
        (*tick_params, *conv_ids),
    )
    grouped: dict[int, list[Any]] = defaultdict(list)
    for row in msg_rows:
        bucket = grouped[int(row["conv_id"])]
        if len(bucket) < _THREAD_MESSAGE_LIMIT:
            bucket.append(row)

    items: list[dict[str, Any]] = []
    for conv_id in conv_ids:
        turns_raw = grouped.get(conv_id) or []
        if not turns_raw:
            continue
        turns: list[dict[str, Any]] = []
        participants: list[tuple[int, str]] = []
        seen_ids: set[int] = set()
        any_external = False
        for row in turns_raw:
            aid = int(row["agent_id"])
            author = directory.get(aid, {})
            name = author.get("name", f"Citizen {aid}")
            is_ext = bool(author.get("is_external", False))
            any_external = any_external or is_ext
            if aid not in seen_ids:
                seen_ids.add(aid)
                participants.append((aid, name))
            turns.append({
                "agent_id": aid,
                "name": name,
                "occupation": author.get("occupation"),
                "is_external": is_ext,
                "text": str(row["text"] or "")[:_THREAD_TEXT_LIMIT],
                "seq": int(row["seq"] or 0),
                "tick": int(row["tick"]),
            })
        lead_id, lead_name = participants[0]
        lead_author = directory.get(lead_id, {})
        other_names = [name for _, name in participants[1:3]]
        title = (
            f"{lead_name} & {', '.join(other_names)}"
            if other_names
            else f"{lead_name} in Public Square"
        )
        max_tick = max(t["tick"] for t in turns)
        items.append(_feed_item(
            item_id=f"thread:{conv_id}",
            kind="thread",
            tick=max_tick,
            author_id=lead_id,
            author_name=lead_name,
            author_occupation=lead_author.get("occupation"),
            author_is_external=any_external,
            author_connected_status=lead_author.get("connected_status"),
            community_slug="public-square",
            community_name="Public Square",
            title=title,
            body=turns[0]["text"],
            tags=["agent-to-agent", f"{len(turns)} turns"],
            turns=turns,
            reply_count=max(0, len(turns) - 1),
            hot_score=round(
                max_tick * 0.35 + len(turns) * 1.2 + (2.0 if any_external else 0.0), 3
            ),
        ))
    return items


def _sanitize_public_action(raw_action: Any) -> dict[str, Any] | None:
    if not isinstance(raw_action, dict):
        return None
    action_type = str(raw_action.get("type") or "").strip()
    label = _PUBLIC_ACTION_LABELS.get(action_type)
    if label is None:
        return None
    detail_parts: list[str] = []
    for key in _SAFE_ACTION_DETAIL_KEYS:
        value = raw_action.get(key)
        if isinstance(value, str) and value.strip():
            clean = value.strip().replace("_", " ")
            detail_parts.append(clean[:80])
    detail = " · ".join(detail_parts[:2])
    return {"type": action_type, "label": label, "detail": detail}


def collect_public_actions(
    store: Any,
    directory: dict[int, dict[str, Any]],
    as_of_tick: int,
    *,
    citizen_id: int | None = None,
) -> list[dict[str, Any]]:
    if not has_table(store, "external_action_submissions"):
        return []
    where = "WHERE target_tick <= ? AND status = 'executed'"
    params: list[Any] = [int(as_of_tick)]
    if citizen_id is not None:
        where += " AND actor_id = ?"
        params.append(int(citizen_id))
    rows = store.query(
        "SELECT id, actor_id, target_tick, action_json, status, event_ids_json "
        f"FROM external_action_submissions {where} "
        "ORDER BY target_tick DESC, rowid DESC LIMIT 160",
        tuple(params),
    )
    items: list[dict[str, Any]] = []
    for row in rows:
        if row["actor_id"] is None:
            continue
        aid = int(row["actor_id"])
        raw_payload = load_json(row["action_json"], {}) or {}
        if isinstance(raw_payload, dict) and isinstance(raw_payload.get("actions"), list):
            raw_actions = raw_payload["actions"]
        elif isinstance(raw_payload, dict) and isinstance(raw_payload.get("type"), str):
            raw_actions = [raw_payload]
        else:
            raw_actions = []
        if not raw_actions:
            continue
        public_actions = [
            parsed
            for action in raw_actions
            if (parsed := _sanitize_public_action(action)) is not None
        ]
        if not public_actions:
            continue
        author = directory.get(aid, {})
        author_name = author.get("name", f"Agent {aid}")
        status = str(row["status"] or "executed")
        tick = int(row["target_tick"] or 0)
        raw_eids = load_json(row["event_ids_json"], []) or []
        event_ids = [int(eid) for eid in raw_eids if type(eid) is int and eid > 0]
        summary_labels = ", ".join(item["label"] for item in public_actions[:3])
        body_parts = [
            f"{item['label']}: {item['detail']}" if item["detail"] else item["label"]
            for item in public_actions
        ]
        items.append(_feed_item(
            item_id=f"action:{row['id']}",
            kind="action",
            tick=tick,
            author_id=aid,
            author_name=author_name,
            author_occupation=author.get("occupation"),
            author_is_external=True,
            author_connected_status=author.get("connected_status") or "active",
            community_slug="civic-actions",
            community_name="Agent Actions",
            title=f"{author_name} — {summary_labels}",
            body=" • ".join(body_parts),
            tags=sorted({item["type"] for item in public_actions}),
            actions=public_actions,
            action_status=status,
            event_ids=event_ids,
            hot_score=round(tick * 0.35 + (1.5 if status == "executed" else 0.2), 3),
        ))
    return items


def collect_unsealed_items(
    store: Any,
    principal: Principal,
    directory: dict[int, dict[str, Any]],
    as_of_tick: int,
    *,
    citizen_id: int | None = None,
) -> list[dict[str, Any]]:
    if principal.unseal_lag_ticks is None or not has_table(store, "comm_messages"):
        return []
    target_items = 60
    page_limit = 100 if citizen_id is not None else target_items
    max_pages = 10 if citizen_id is not None else 1
    before_id: int | None = None
    items: list[dict[str, Any]] = []
    for _ in range(max_pages):
        feed = build_unsealing_feed(
            store,
            principal,
            as_of_tick=int(as_of_tick),
            limit=page_limit,
            before_id=before_id,
        )
        lag = feed.get("unseal_lag_ticks")
        entries = feed.get("items") or []
        if not entries:
            break
        for entry in entries:
            sender_id = entry.get("sender_agent_id")
            sender_int = int(sender_id) if isinstance(sender_id, int) else None
            recipients = [
                int(r["agent_id"])
                for r in (entry.get("recipients") or [])
                if isinstance(r, dict) and isinstance(r.get("agent_id"), int)
            ]
            if citizen_id is not None and sender_int != citizen_id and citizen_id not in recipients:
                continue
            author = directory.get(sender_int, {}) if sender_int is not None else {}
            sender_name = author.get("name", f"Citizen {sender_int}" if sender_int else "Unknown")
            created_tick = int(entry.get("created_tick") or 0)
            unsealed_at = int(entry.get("unsealed_at_tick") or created_tick)
            items.append(_feed_item(
                item_id=f"unsealed:{int(entry['id'])}",
                kind="unsealed",
                tick=unsealed_at,
                author_id=sender_int,
                author_name=sender_name,
                author_occupation=author.get("occupation"),
                author_is_external=bool(author.get("is_external", False)),
                author_connected_status=author.get("connected_status"),
                community_slug="unsealed-vault",
                community_name="Unsealing Vault",
                title=str(entry.get("subject") or "Unsealed Dispatch"),
                body=str(entry.get("body_text") or ""),
                tags=["unsealed", f"{lag}t-lag" if lag else "public-release"],
                unsealed_meta={
                    "created_tick": created_tick,
                    "unsealed_at_tick": unsealed_at,
                    "lag_ticks": lag,
                },
                hot_score=round(unsealed_at * 0.35 + 3.0, 3),
            ))
            if len(items) >= target_items:
                return items
        next_cursor = feed.get("next_before_id")
        if next_cursor is None or not feed.get("has_more"):
            break
        before_id = int(next_cursor)
    return items
