"""Market and tech digest pipeline (Phase 1).

  feeds + Google News searches  ->  brief.news_items (dedupe by URL)
  -> Claude Haiku 5.5 relevance scoring (structured output)
  -> top items -> Claude Sonnet 5.5 writes a one-page digest (optional web search for watchlist gaps)
  -> source validation (only real, provided URLs) -> brief.digests -> delivery to the principal
Every step is written to core.agent_runs, core.audit_log and core.cost_ledger.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from ...config import Settings
from ...db import as_json, execute, query, query_one
from ...delivery import deliver_digest
from ...llm import LLM
from ...runlog import audit, check_budget, finish_run, record_costs, start_run
from .feeds import Feed, FeedResult, fetch_all, google_news_feed
from .prompts import DEFAULT_PROFILE
from .scoring import score_items
from .writer import write_digest

AGENT, CAPABILITY = "briefing", "market_digest"
WINDOW = {"daily": timedelta(hours=26), "weekly": timedelta(days=7)}
REUSE_LOOKBACK = timedelta(days=14)   # don't repeat stories used in recent digests
MAX_WATCH_FEEDS = 25
WATCH_LABEL = "Watchlist"
DIGEST_TZ = "America/New_York"


def load_watch_names(conn) -> list[str]:
    rows = query(conn, """
        SELECT name FROM brief.companies WHERE relationship IN ('watchlist','competitor','prospect')
        UNION
        SELECT coalesce(c.name, w.term) FROM brief.watchlist w LEFT JOIN brief.companies c ON c.id = w.company_id
        ORDER BY 1""")
    return [r["name"] for r in rows if r["name"]]


def build_feeds(conn, topics: list[dict], watch_names: list[str], cadence: str) -> list[Feed]:
    days = 1 if cadence == "daily" else 7
    feeds = [Feed(r["name"], r["url"]) for r in query(conn, "SELECT name, url FROM brief.feeds WHERE active ORDER BY id")]
    feeds += [google_news_feed(" OR ".join(f"({k})" for k in t["keywords"]) if t.get("keywords") else t["name"], days,
                               label=t["name"]) for t in topics]
    feeds += [google_news_feed(f'"{n}"', days) for n in watch_names[:MAX_WATCH_FEEDS]]
    return feeds


def store_articles(conn, results: list[FeedResult]) -> int:
    new = 0
    for res in results:
        execute(conn, "UPDATE brief.feeds SET last_fetched_at = now(), last_status = %s WHERE url = %s",
                (res.error or f"ok ({len(res.articles)} items)", res.feed.url))
        for a in res.articles:
            row = query_one(conn, """
                INSERT INTO brief.news_items (url, source, title, published_at, summary)
                VALUES (%s, %s, %s, %s, %s) ON CONFLICT (url) DO NOTHING RETURNING id""",
                            (a.url, a.source, a.title, a.published_at, a.summary))
            new += row is not None
    return new


def candidates(conn, cadence: str, now: datetime) -> list[dict]:
    return query(conn, """
        SELECT id, url, source, title, summary, relevance, topic_ids, company_ids,
               coalesce(published_at, fetched_at) AS published
        FROM brief.news_items n
        WHERE coalesce(published_at, fetched_at) >= %s
          AND NOT EXISTS (SELECT 1 FROM brief.digests d, jsonb_array_elements(d.sources) s
                          WHERE d.created_at >= %s AND s->>'url' = n.url)
        ORDER BY published DESC""", (now - WINDOW[cadence], now - REUSE_LOOKBACK))


def match_companies(text: str, companies: list[dict]) -> list:
    low = text.lower()
    return [c["id"] for c in companies if c["name"].lower() in low]


def run(conn, llm: LLM, settings: Settings, *, cadence: str = "daily", trigger: str = "schedule",
        deliver: bool = True, commit: bool = True, now: datetime | None = None,
        fetcher: Callable[[list[Feed]], list[FeedResult]] = fetch_all) -> dict:
    if cadence not in WINDOW:
        raise ValueError("cadence must be 'daily' or 'weekly'")
    now = now or datetime.now(timezone.utc)
    commit_fn = conn.commit if commit else (lambda: None)
    profile = settings.principal_profile or DEFAULT_PROFILE
    web_search = settings.web_search_available

    check_budget(conn, AGENT)
    run_id = start_run(conn, agent=AGENT, capability=CAPABILITY, trigger=trigger,
                       input={"cadence": cadence, "web_search": web_search,
                              "models": [settings.model_filter, settings.model_writer]})
    commit_fn()
    try:
        topics = query(conn, "SELECT id, name, keywords FROM brief.topics WHERE active ORDER BY id")
        companies = query(conn, """SELECT id, name FROM brief.companies
                                   WHERE relationship IN ('watchlist','competitor','prospect')""")
        watch_names = load_watch_names(conn)

        # 1. Ingest
        feeds = build_feeds(conn, topics, watch_names, cadence)
        results = fetcher(feeds)
        new_count = store_articles(conn, results)
        failed = [f"{r.feed.name}: {r.error}" for r in results if r.error]
        audit(conn, actor=AGENT, run_id=run_id, action="feeds_fetched",
              details={"feeds": len(feeds), "failed": failed, "new_items": new_count})

        # 2. Score unscored candidates with Haiku
        pool = candidates(conn, cadence, now)
        unscored = [c for c in pool if c["relevance"] is None]
        labels = [t["name"] for t in topics] + [WATCH_LABEL]
        scores, score_records, warnings = score_items(llm, model=settings.model_filter, profile=profile,
                                                      items=unscored, labels=labels) if unscored else ({}, [], [])
        topic_id = {t["name"]: t["id"] for t in topics}
        for item in pool:
            s = scores.get(item["id"])
            if s is None:
                continue
            item["relevance"], item["why"], item["label"] = s.relevance, s.why, s.label
            item["topic_ids"] = [topic_id[s.label]] if s.label in topic_id else []
            item["company_ids"] = match_companies(f"{item['title']} {item['summary']}", companies)
            execute(conn, "UPDATE brief.news_items SET relevance = %s, topic_ids = %s::int[], company_ids = %s::uuid[] WHERE id = %s",
                    (s.relevance, item["topic_ids"], [str(c) for c in item["company_ids"]], item["id"]))
        cost = record_costs(conn, run_id=run_id, agent=AGENT, records=score_records)
        audit(conn, actor=AGENT, run_id=run_id, action="items_scored",
              details={"candidates": len(pool), "scored": len(scores), "warnings": warnings,
                       "model": settings.model_filter, "cost_usd": cost})

        # 3. Pick the best items
        id_to_topic = {t["id"]: t["name"] for t in topics}
        for item in pool:  # items scored in an earlier run today
            item.setdefault("why", "")
            item.setdefault("label", id_to_topic.get((item["topic_ids"] or [None])[0])
                            or (WATCH_LABEL if item["company_ids"] else "none"))
        chosen = sorted((c for c in pool if (c["relevance"] or 0) >= settings.digest_min_relevance),
                        key=lambda c: c["relevance"], reverse=True)[:settings.digest_max_items]
        articles = [{"url": c["url"], "title": c["title"], "source": c["source"], "summary": c["summary"] or "",
                     "published": c["published"].isoformat(), "relevance": round(c["relevance"], 2),
                     "label": c["label"], "why": c["why"]} for c in chosen]

        # 4. Write
        date_label = now.astimezone(ZoneInfo(DIGEST_TZ)).strftime("%a %b %d, %Y")
        title_period = date_label if cadence == "daily" else f"week ending {date_label}"
        if articles or (web_search and watch_names):
            draft = write_digest(llm, model=settings.model_writer, effort=settings.writer_effort, profile=profile,
                                 cadence=cadence, date_label=title_period, articles=articles,
                                 watch_names=watch_names, web_search=web_search,
                                 max_searches=settings.web_search_max_uses)
            markdown, sources = draft.markdown, draft.sources
            cost += record_costs(conn, run_id=run_id, agent=AGENT, records=draft.records)
            audit(conn, actor=AGENT, run_id=run_id, action="digest_written",
                  details={"model": settings.model_writer, "articles_in": len(articles), "sources": len(sources),
                           "repaired": draft.problems_fixed, "bullets_removed": draft.removed_bullets})
        else:
            markdown = (f"# Market & Tech Digest - {title_period}\n\nQuiet period: no new items scored above "
                        f"{settings.digest_min_relevance} relevance.\n")
            sources = []

        period_start = (now - WINDOW[cadence]).date()
        digest = query_one(conn, """
            INSERT INTO brief.digests (kind, period_start, period_end, body_md, sources, run_id)
            VALUES (%s, %s, %s, %s, %s::jsonb, %s) RETURNING id""",
                           (f"market_{cadence}", period_start, now.date(), markdown, as_json(sources), run_id))

        # 5. Deliver (read-only digest to the principal - no approval step needed)
        delivery = None
        if deliver:
            delivery = deliver_digest(conn, settings, digest_id=digest["id"],
                                      subject=f"Market & Tech Digest - {title_period}", markdown=markdown)
            audit(conn, actor="delivery", run_id=run_id, action="delivered",
                  target=str(digest["id"]), details={k: str(v) for k, v in delivery.items()})

        finish_run(conn, run_id, status="succeeded", output_ref=f"brief.digests:{digest['id']}")
        commit_fn()
        return {"run_id": str(run_id), "digest_id": str(digest["id"]), "articles_used": len(articles),
                "sources": len(sources), "feeds_failed": len(failed), "new_items": new_count,
                "cost_usd": round(cost, 4), "delivery": delivery, "markdown": markdown}
    except Exception as exc:
        if commit:
            conn.rollback()
        finish_run(conn, run_id, status="failed", error=f"{type(exc).__name__}: {exc}"[:2000])
        commit_fn()
        raise
