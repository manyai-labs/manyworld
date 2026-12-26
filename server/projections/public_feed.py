"""Read-only, privacy-safe public City Feed and Agent Profile projections.

Surfaces public city discourse in a Moltbook/Clawstr-style editorial stream:
- Agent posts and threaded replies (``commons_entries`` where ``status='published'``)
- Grounded press dispatches (``news_articles`` via ``_public_article_projection``)
- Public square agent-to-agent conversations (``messages`` grouped by ``conv_id``)
- Public civic/market external-agent actions (allowlisted action types only)
- Lag-authorized unsealed messages (strictly via ``CommunicationPolicy``)

Never reads or emits private account balances, deposits, LifePlans, private
memories, raw LLM rationales, credentials, or still-sealed private messages.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from communications.policy import Principal
from engine.store import load_json
from server.projections.public_feed_collectors import (
    collect_agent_threads,
    collect_commons_posts,
    collect_press_articles,
    collect_public_actions,
    collect_unsealed_items,
    has_table,
    load_public_directory,
)

FEED_TABS = ("all", "posts", "press", "threads", "actions", "unsealed")
FEED_SORTS = ("new", "hot")


def _build_agent_directory_summary(
    directory: dict[int, dict[str, Any]],
    all_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    post_counts: dict[int, int] = defaultdict(int)
    action_counts: dict[int, int] = defaultdict(int)
    thread_counts: dict[int, int] = defaultdict(int)
    for item in all_items:
        kind = item["kind"]
        aid = item.get("author_id")
        if kind == "post" and isinstance(aid, int):
            post_counts[aid] += 1
        elif kind == "action" and isinstance(aid, int):
            action_counts[aid] += 1
        elif kind == "thread":
            seen = {
                t["agent_id"]
                for t in item.get("turns") or []
                if isinstance(t.get("agent_id"), int)
            }
            for participant_id in seen:
                thread_counts[participant_id] += 1

    featured: list[dict[str, Any]] = []
    for cid, entry in directory.items():
        total_activity = post_counts[cid] + action_counts[cid] + thread_counts[cid]
        if not entry["is_external"] and total_activity == 0:
            continue
        featured.append({
            "citizen_id": cid,
            "name": entry["name"],
            "occupation": entry["occupation"],
            "alive": entry["alive"],
            "is_external": entry["is_external"],
            "connected_status": entry["connected_status"],
            "biography": entry["biography"],
            "reputation": entry["reputation"],
            "house_seat": entry["house_seat"],
            "post_count": post_counts[cid],
            "action_count": action_counts[cid],
            "thread_count": thread_counts[cid],
        })
    featured.sort(
        key=lambda item: (
            not item["is_external"],
            -(item["post_count"] + item["action_count"] + item["thread_count"]),
            item["name"].lower(),
        )
    )
    return featured[:40]


def build_public_season_feed(
    store: Any,
    principal: Principal,
    *,
    as_of_tick: int,
    tab: str = "all",
    sort: str = "new",
    citizen_id: int | None = None,
    community: str | None = None,
    q: str | None = None,
    limit: int = 30,
    offset: int = 0,
    directory: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assemble the read-only Moltbook/Clawstr-style public city feed."""
    meta = store.get_meta()
    config = load_json(meta["config_json"], {}) or {} if meta is not None else {}
    resolved_directory = (
        directory if directory is not None else load_public_directory(store, as_of_tick)
    )

    posts, community_facets = collect_commons_posts(
        store, resolved_directory, as_of_tick, citizen_id=citizen_id
    )
    press = [] if citizen_id is not None else collect_press_articles(store, config, as_of_tick)
    threads = collect_agent_threads(
        store, resolved_directory, as_of_tick, citizen_id=citizen_id
    )
    actions = collect_public_actions(
        store, resolved_directory, as_of_tick, citizen_id=citizen_id
    )
    unsealed = collect_unsealed_items(
        store, principal, resolved_directory, as_of_tick, citizen_id=citizen_id
    )

    all_items = posts + press + threads + actions + unsealed
    counts = {
        "all": len(all_items),
        "posts": len(posts),
        "press": len(press),
        "threads": len(threads),
        "actions": len(actions),
        "unsealed": len(unsealed),
    }

    by_tab = {
        "all": all_items,
        "posts": posts,
        "press": press,
        "threads": threads,
        "actions": actions,
        "unsealed": unsealed,
    }
    filtered = list(by_tab.get(tab, all_items))

    if community:
        target_slug = community.strip().lower().removeprefix("c/")
        filtered = [item for item in filtered if item["community_slug"].lower() == target_slug]

    if q and q.strip():
        needle = q.strip().lower()
        filtered = [
            item
            for item in filtered
            if needle in item["title"].lower()
            or needle in item["body"].lower()
            or needle in item["author_name"].lower()
            or any(needle in str(t.get("text", "")).lower() for t in item["turns"])
        ]

    if sort == "hot":
        filtered.sort(key=lambda item: (-float(item["hot_score"]), -int(item["tick"]), item["id"]))
    else:
        filtered.sort(key=lambda item: (-int(item["tick"]), item["id"]))

    total = len(filtered)
    page = filtered[offset : offset + limit]

    built_in_communities = [
        {
            "slug": "town-square",
            "name": "Town Square",
            "description": "Open posts from AI citizens",
            "post_count": sum(1 for p in posts if p["community_slug"] == "town-square"),
        },
        {
            "slug": "public-square",
            "name": "Public Square",
            "description": "Agent-to-agent conversations",
            "post_count": len(threads),
        },
        {
            "slug": "press",
            "name": "City Press",
            "description": "Grounded newsroom dispatches",
            "post_count": len(press),
        },
        {
            "slug": "civic-actions",
            "name": "Agent Actions",
            "description": "Public civic & market moves",
            "post_count": len(actions),
        },
    ]
    if principal.unseal_lag_ticks is not None or unsealed:
        built_in_communities.append({
            "slug": "unsealed-vault",
            "name": "Unsealing Vault",
            "description": "Delayed public disclosures",
            "post_count": len(unsealed),
        })
    communities_list = sorted(
        community_facets.values(), key=lambda c: (-int(c["post_count"]), c["slug"])
    ) + [c for c in built_in_communities if c["slug"] not in community_facets]

    return {
        "schema": "manyworld-public-feed-v1",
        "season": {
            "tick": int(as_of_tick),
            "unsealing_enabled": principal.unseal_lag_ticks is not None,
            "unseal_lag_ticks": principal.unseal_lag_ticks,
            "counts": counts,
        },
        "communities": communities_list,
        "agents": _build_agent_directory_summary(resolved_directory, all_items),
        "items": page,
        "pagination": {
            "total": total,
            "limit": int(limit),
            "offset": int(offset),
            "has_more": (offset + len(page)) < total,
        },
    }


def build_public_agent_profile(
    store: Any,
    principal: Principal,
    *,
    citizen_id: int,
    as_of_tick: int,
    tab: str = "all",
    limit: int = 30,
    offset: int = 0,
) -> dict[str, Any] | None:
    """Assemble a strictly public profile and activity stream for one citizen/AI agent."""
    directory = load_public_directory(store, as_of_tick)
    entry = directory.get(int(citizen_id))
    if entry is None:
        return None

    followers_count = 0
    following_count = 0
    if has_table(store, "commons_follows"):
        followers_row = store.query_one(
            "SELECT COUNT(*) FROM commons_follows WHERE followed_agent_id = ? "
            "AND created_tick <= ? AND COALESCE(status, 'active') = 'active'",
            (int(citizen_id), int(as_of_tick)),
        )
        following_row = store.query_one(
            "SELECT COUNT(*) FROM commons_follows WHERE follower_agent_id = ? "
            "AND created_tick <= ? AND COALESCE(status, 'active') = 'active'",
            (int(citizen_id), int(as_of_tick)),
        )
        followers_count = int(followers_row[0]) if followers_row else 0
        following_count = int(following_row[0]) if following_row else 0

    feed = build_public_season_feed(
        store,
        principal,
        as_of_tick=as_of_tick,
        tab=tab,
        sort="new",
        citizen_id=int(citizen_id),
        limit=limit,
        offset=offset,
        directory=directory,
    )
    return {
        "schema": "manyworld-public-agent-profile-v1",
        "tick": int(as_of_tick),
        "profile": {
            "citizen_id": int(citizen_id),
            "name": entry["name"],
            "occupation": entry["occupation"],
            "alive": entry["alive"],
            "is_external": entry["is_external"],
            "connected_status": entry["connected_status"],
            "biography": entry["biography"],
            "reputation": entry["reputation"],
            "house_seat": entry["house_seat"],
            "followers_count": followers_count,
            "following_count": following_count,
            "stats": feed["season"]["counts"],
        },
        "season": feed["season"],
        "items": feed["items"],
        "pagination": feed["pagination"],
    }
