"""Resumen visual tipo «Wrapped» para compartir (HTML autocontenido, sin scripts ni red).

Todo sale de SQL determinista sobre el historial importado: ningún LLM interviene aquí.
No incluye mensajes ni citas del chat. Los identificadores de autor (nombres o teléfonos) solo entran
si se piden explícitamente (`include_authors=True`); por defecto se muestran únicamente métricas
agregadas, fuentes compartidas, stickers y la curva de concentración.
"""
from __future__ import annotations

import base64
import json
import re
from datetime import UTC, date, datetime, timedelta
from html import escape as e
from pathlib import Path

from . import dates, resources, stats, stickers
from .dates import MONTHS, fmt_day, month_label, range_label
from .report import _d, _n, _pct

CSS = Path(__file__).with_name("wrapped.css").read_text(encoding="utf-8")

# Agrupa acortadores y subdominios móviles bajo la misma fuente de referencia.
DOMAIN_ALIASES = {
    "youtu.be": "youtube.com",
    "m.youtube.com": "youtube.com",
    "music.youtube.com": "youtube.com",
    "twitter.com": "x.com",
    "mobile.twitter.com": "x.com",
    "vt.tiktok.com": "tiktok.com",
    "vm.tiktok.com": "tiktok.com",
    "m.tiktok.com": "tiktok.com",
    "lnkd.in": "linkedin.com",
    "fb.watch": "facebook.com",
    "m.facebook.com": "facebook.com",
    "fb.com": "facebook.com",
    "instagr.am": "instagram.com",
    "redd.it": "reddit.com",
}

# Dominios que suelen apuntar a invitaciones, reuniones, formularios o archivos privados: no salen como enlaces públicos.
PRIVATE_LINK_DOMAINS = frozenset({
    "chat.whatsapp.com", "wa.me", "whatsapp.com",
    "docs.google.com", "drive.google.com", "meet.google.com", "calendar.google.com", "forms.gle", "share.google",
    "zoom.us", "us02web.zoom.us", "us04web.zoom.us", "us05web.zoom.us", "us06web.zoom.us",
    "teams.microsoft.com", "teams.live.com", "webex.com",
    "lu.ma", "calendly.com", "notion.site", "dropbox.com", "1drv.ms", "sharepoint.com",
    "discord.gg", "t.me", "typeform.com", "airtable.com",
    "bit.ly", "tinyurl.com", "shorturl.at",
})

_PHONE_LABEL_RE = re.compile(r"^\s*~?\s*\+?\d[\d\s().-]{6,}\d\s*$")
_UUID_TITLE_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>)\]]+", re.I)

SOCIAL_DOMAINS = frozenset({
    "x.com", "youtube.com", "linkedin.com", "instagram.com", "facebook.com",
    "tiktok.com", "reddit.com", "threads.net", "threads.com", "bsky.app",
    "vimeo.com", "twitch.tv", "spotify.com", "open.spotify.com", "pinterest.com",
})

AI_TECH_DOMAINS = frozenset({
    "openai.com", "chatgpt.com", "anthropic.com", "claude.ai", "anthropic.skilljar.com",
    "github.com", "gist.github.com", "huggingface.co", "arxiv.org", "perplexity.ai",
    "deepmind.google", "ai.google.dev", "gemini.google.com", "aistudio.google.com",
    "notebooklm.google.com", "ollama.com", "deepseek.com", "mistral.ai", "x.ai",
    "cursor.com", "openrouter.ai", "modelcontextprotocol.io", "langchain.com",
    "n8n.io", "replit.com", "vercel.com", "cloudflare.com", "kaggle.com", "paperswithcode.com",
})


def canonical_domain(domain: str) -> str:
    d = (domain or "").strip().lower().removeprefix("www.")
    return DOMAIN_ALIASES.get(d, d)


def _is_phone_author(label: str, kind: str | None = None) -> bool:
    if kind == "phone":
        return True
    return bool(_PHONE_LABEL_RE.match(label or ""))


def _clean_author_label(label: str) -> str:
    """Quita el prefijo '~ ' con el que WhatsApp marca nombres de perfil."""
    cleaned = re.sub(r"^\s*~\s*", "", (label or "").replace("\u202f", " ").replace("\u00a0", " ")).strip()
    return cleaned or label.strip()

# Índice 0 = domingo, como devuelve stats.py (strftime('%w')).
WEEKDAYS_SUN = [dates.WEEKDAYS[i - 1].capitalize() for i in range(7)]
# Orden visual de lunes a domingo para el mapa de calor: (índice en stats, etiqueta corta).
WEEKDAY_ROWS = [(1, "Lun"), (2, "Mar"), (3, "Mié"), (4, "Jue"), (5, "Vie"), (6, "Sáb"), (0, "Dom")]

DAYPARTS = (
    ("madrugada", "Madrugada", "00:00 – 05:59", range(6)),
    ("manana", "Mañana", "06:00 – 11:59", range(6, 12)),
    ("tarde", "Tarde", "12:00 – 17:59", range(12, 18)),
    ("noche", "Noche", "18:00 – 23:59", range(18, 24)),
)

MEDIA_LABELS = {
    "image": "Fotos e imágenes",
    "sticker": "Stickers",
    "video": "Videos",
    "audio": "Audios y notas de voz",
    "gif": "GIFs",
    "document": "Documentos",
    "contact": "Tarjetas de contacto",
    "attachment": "Adjuntos (fotos, videos, archivos)",
    "unknown": "Otra multimedia omitida",
}

NIGHT_OWL_MIN = 5
LONG_FORM_MIN_MESSAGES = 10
TOP_STICKERS_LIMIT = 9


def _longest_streak(daily: list[dict]) -> dict | None:
    """Racha más larga de días calendario consecutivos con al menos un mensaje de participante."""
    if not daily:
        return None
    best = (0, None, None)
    cur_len, cur_start, prev = 0, None, None
    for row in daily:
        d = date.fromisoformat(row["day"])
        if prev is not None and d == prev + timedelta(days=1):
            cur_len += 1
        else:
            cur_len, cur_start = 1, d
        if cur_len > best[0]:
            best = (cur_len, cur_start, d)
        prev = d
    return {"days": best[0], "start": best[1].isoformat(), "end": best[2].isoformat()}


def _dayparts(hours: list[int], total: int) -> list[dict]:
    out = []
    for key, label, span, rng in DAYPARTS:
        cnt = sum(hours[h] for h in rng)
        out.append({"key": key, "label": label, "span": span, "messages": cnt,
                    "share": round(cnt / total, 4) if total else None})
    return out


def _period_badge(s: dict) -> tuple[str, str]:
    """Etiqueta corta (p. ej. '2026') y rango legible en español para la portada."""
    p = s["period"]
    d0 = p["from"] or p["first_day"]
    d1 = p["to"] or p["last_day"]
    if not d0 or not d1:
        return "Sin datos", "Sin registros en el período seleccionado"
    y0, y1 = d0[:4], d1[:4]
    badge = y0 if y0 == y1 else f"{y0}–{y1}"
    span = range_label(d0, d1)
    if y0 == y1:
        span = f"{span} de {y0}"
    return badge, span


def _word_metrics(con, chat_id: int, d_from: str | None, d_to: str | None, include_authors: bool) -> tuple[dict, list[dict]]:
    """Cuenta palabras sobre `content_text` de mensajes de participantes (separación por espacios)."""
    w, p = stats._where(chat_id, d_from, d_to)
    wm = w + " AND m.record_type = 'message' AND m.content_text <> ''"
    total_words, text_msgs = 0, 0
    by_author: dict[int, list[int]] = {}
    if include_authors:
        sql = f"""SELECT {stats.AUTHOR_KEY} k, m.content_text
                  FROM messages m LEFT JOIN authors a ON a.id = m.author_id WHERE {wm}"""
        for r in con.execute(sql, p):
            wc = len(r["content_text"].split())
            if wc <= 0:
                continue
            total_words += wc
            text_msgs += 1
            if r["k"] is not None:
                acc = by_author.setdefault(r["k"], [0, 0])
                acc[0] += wc
                acc[1] += 1
    else:
        for r in con.execute(f"SELECT m.content_text FROM messages m WHERE {wm}", p):
            wc = len(r["content_text"].split())
            if wc > 0:
                total_words += wc
                text_msgs += 1
    summary = {
        "total_words": total_words,
        "text_messages": text_msgs,
        "avg_words": round(total_words / text_msgs, 1) if text_msgs else None,
    }
    author_avgs: list[dict] = []
    if include_authors and by_author:
        labels = {r["id"]: r["display_label"] for r in con.execute("SELECT id, display_label FROM authors WHERE chat_id=?", (chat_id,))}
        for aid, (wc, mc) in by_author.items():
            if mc >= LONG_FORM_MIN_MESSAGES:
                author_avgs.append({"author_id": aid, "label": labels.get(aid, "—"),
                                    "avg_words": round(wc / mc, 1), "messages": mc, "words": wc})
        author_avgs.sort(key=lambda x: (-x["avg_words"], -x["messages"], x["label"]))
    return summary, author_avgs


def _author_extras(con, chat_id: int, d_from: str | None, d_to: str | None) -> dict:
    """Conteos por autor para los destacados deterministas: enlaces, madrugada y encuestas."""
    w, p = stats._where(chat_id, d_from, d_to)
    wm = w + " AND m.record_type = 'message'"
    labels = {r["id"]: r["display_label"] for r in con.execute("SELECT id, display_label FROM authors WHERE chat_id=?", (chat_id,))}

    link_sharers = [
        {"author_id": r["k"], "label": labels.get(r["k"], "—"), "links": r["links"], "messages": r["msgs"]}
        for r in con.execute(
            f"""SELECT {stats.AUTHOR_KEY} k, COUNT(*) links, COUNT(DISTINCT l.message_id) msgs
                FROM links l JOIN messages m ON m.id = l.message_id JOIN authors a ON a.id = m.author_id
                WHERE {wm} GROUP BY k ORDER BY links DESC, msgs DESC, k LIMIT 5""", p)
    ]

    night_row = con.execute(
        f"""SELECT {stats.AUTHOR_KEY} k, COUNT(*) n FROM messages m JOIN authors a ON a.id = m.author_id
            WHERE {wm} AND CAST(strftime('%H', m.ts_local) AS INTEGER) < 6
            GROUP BY k ORDER BY n DESC, k LIMIT 1""", p).fetchone()
    night_owl = ({"author_id": night_row["k"], "label": labels.get(night_row["k"], "—"), "messages": night_row["n"]}
                 if night_row and night_row["n"] >= NIGHT_OWL_MIN else None)

    poll_row = con.execute(
        f"""SELECT {stats.AUTHOR_KEY} k, COUNT(*) n FROM messages m JOIN authors a ON a.id = m.author_id
            WHERE {wm} AND m.is_poll = 1 GROUP BY k ORDER BY n DESC, k LIMIT 1""", p).fetchone()
    poll_maker = ({"author_id": poll_row["k"], "label": labels.get(poll_row["k"], "—"), "polls": poll_row["n"]}
                  if poll_row and poll_row["n"] > 0 else None)

    return {"link_sharers": link_sharers, "night_owl": night_owl, "poll_maker": poll_maker}


def _build_awards(authors_list: list[dict], sticker_senders: list[dict], extras: dict, author_words: list[dict]) -> list[dict]:
    """Menciones deterministas: cada una declara el conteo exacto y la regla usada."""
    out: list[dict] = []
    if authors_list:
        top = authors_list[0]
        out.append({"kicker": "Más mensajes enviados", "label": top["label"],
                    "value": f"{_n(top['messages'])} mensajes ({_pct(top['share'])})",
                    "rule": "Mayor volumen de mensajes de participante en el período."})
        most_days = max(authors_list, key=lambda a: (a["active_days"], a["messages"]))
        out.append({"kicker": "Más constante", "label": most_days["label"],
                    "value": f"{_n(most_days['active_days'])} días activos",
                    "rule": "Días calendario distintos con al menos un mensaje."})
    if extras["link_sharers"]:
        cur = extras["link_sharers"][0]
        out.append({"kicker": "Mayor fuente de enlaces", "label": cur["label"],
                    "value": f"{_n(cur['links'])} enlaces en {_n(cur['messages'])} mensajes",
                    "rule": "Total de URLs compartidas en el período."})
    if sticker_senders:
        st = sticker_senders[0]
        out.append({"kicker": "Más stickers enviados", "label": st["label"],
                    "value": f"{_n(st['times'])} stickers",
                    "rule": "Cuenta todos los mensajes de sticker, con o sin imagen."})
    if extras["night_owl"]:
        no = extras["night_owl"]
        out.append({"kicker": "Más noctámbulo", "label": no["label"],
                    "value": f"{_n(no['messages'])} mensajes de madrugada",
                    "rule": f"Mensajes entre 00:00 y 05:59 hora local (mínimo {NIGHT_OWL_MIN})."})
    if author_words:
        lf = author_words[0]
        out.append({"kicker": "Mensajes más extensos", "label": lf["label"],
                    "value": f"{_d(lf['avg_words'])} palabras por mensaje",
                    "rule": f"Promedio en {_n(lf['messages'])} mensajes con texto (mínimo {LONG_FORM_MIN_MESSAGES})."})
    if extras["poll_maker"]:
        pm = extras["poll_maker"]
        out.append({"kicker": "Más encuestas creadas", "label": pm["label"],
                    "value": f"{_n(pm['polls'])} encuesta{'s' if pm['polls'] != 1 else ''}",
                    "rule": "Encuestas de WhatsApp publicadas en el período."})
    return out


def _canonical_domains(con, chat_id: int, d_from: str | None, d_to: str | None, limit: int = 10,
                       exclude_private: bool = False) -> list[dict]:
    """Top dominios agrupando acortadores (p. ej. youtu.be → youtube.com, twitter.com → x.com)."""
    w, p = stats._where(chat_id, d_from, d_to)
    wm = w + " AND m.record_type = 'message'"
    rows = con.execute(
        f"SELECT l.domain, l.message_id FROM links l JOIN messages m ON m.id = l.message_id WHERE {wm}", p
    ).fetchall()
    total = len(rows)
    agg: dict[str, dict] = {}
    for r in rows:
        dom = canonical_domain(r["domain"])
        if not dom or (exclude_private and _is_private_domain(dom)):
            continue
        cur = agg.setdefault(dom, {"domain": dom, "links": 0, "msgs": set()})
        cur["links"] += 1
        cur["msgs"].add(r["message_id"])
    ranked = sorted(agg.values(), key=lambda x: (-x["links"], -len(x["msgs"]), x["domain"]))[:limit]
    return [{"domain": x["domain"], "links": x["links"], "messages": len(x["msgs"]),
             "share": round(x["links"] / total, 4) if total else None} for x in ranked]


def _is_private_domain(domain: str) -> bool:
    d = (domain or "").strip().lower().removeprefix("www.")
    return d in PRIVATE_LINK_DOMAINS or any(d.endswith("." + priv) for priv in PRIVATE_LINK_DOMAINS)


def _link_breakdown(con, chat_id: int, d_from: str | None, d_to: str | None, exclude_private: bool = False) -> tuple[list[dict], list[dict]]:
    """Clasifica determinísticamente los enlaces por tipo de fuente y saca el ranking de labs de IA, código y papers."""
    w, p = stats._where(chat_id, d_from, d_to)
    wm = w + " AND m.record_type = 'message'"
    rows = con.execute(
        f"SELECT l.domain, l.message_id FROM links l JOIN messages m ON m.id = l.message_id WHERE {wm}", p
    ).fetchall()
    buckets = {"social": 0, "media": 0, "ai_tech": 0, "other": 0}
    ai_agg: dict[str, dict] = {}
    total = 0
    for r in rows:
        dom = canonical_domain(r["domain"])
        if not dom or (exclude_private and _is_private_domain(dom)):
            continue
        total += 1
        if dom in SOCIAL_DOMAINS:
            buckets["social"] += 1
        elif resources.media_outlet(dom):
            buckets["media"] += 1
        elif dom in AI_TECH_DOMAINS:
            buckets["ai_tech"] += 1
            cur = ai_agg.setdefault(dom, {"domain": dom, "links": 0, "msgs": set()})
            cur["links"] += 1
            cur["msgs"].add(r["message_id"])
        else:
            buckets["other"] += 1
    meta = [
        ("social", "Redes sociales"),
        ("ai_tech", "Labs de IA, código y papers"),
        ("media", "Medios de comunicación"),
        ("other", "Otros sitios, blogs y herramientas"),
    ]
    ecosystem = [
        {"key": k, "label": lbl, "links": buckets[k], "share": round(buckets[k] / total, 4) if total else None}
        for k, lbl in meta
    ]
    ai_ranked = sorted(ai_agg.values(), key=lambda x: (-x["links"], -len(x["msgs"]), x["domain"]))[:8]
    ai_domains = [{"domain": x["domain"], "links": x["links"], "messages": len(x["msgs"]),
                   "share": round(x["links"] / total, 4) if total else None} for x in ai_ranked]
    return ecosystem, ai_domains


def _media_blocks(con, chat_id: int, d_from: str | None, d_to: str | None) -> tuple[dict, dict]:
    """Resumen de medios de prensa (catálogo fijo de resources.py) en una sola consulta:
    devuelve la vista desglosada (`media_outlets`, usada por el paquete web) y la compacta (`media`, usada por HTML)."""
    ms = resources.media_summary(con, chat_id, d_from, d_to, limit_outlets=500, limit_links=12)
    outlets = ms["outlets"]
    cr_outlets = [o for o in outlets if o["scope"] == "cr"]
    intl_outlets = [o for o in outlets if o["scope"] == "intl"]
    top_links = [
        {"url": lk["url"], "domain": lk["domain"], "outlet": lk["outlet"], "scope": lk["outlet_scope"],
         "shares": lk["shares"], "last_shared": lk["last_shared"][:10]}
        for lk in ms["links"] if lk["shares"] >= 2
    ][:6]
    media_outlets = {
        "total_links": ms["total_links"],
        "distinct_links": ms["distinct_links"],
        "distinct_outlets": len(outlets),
        "cr_links": sum(o["links"] for o in cr_outlets),
        "intl_links": sum(o["links"] for o in intl_outlets),
        "all_outlets": outlets[:10],
        "cr_outlets": cr_outlets[:8],
        "intl_outlets": intl_outlets[:8],
        "top_links": top_links,
        "note": ms["note"],
    }
    media_total = ms["total_links"]
    media_data = {
        "total_links": media_total,
        "distinct_links": ms["distinct_links"],
        "messages": ms["messages"],
        "distinct_outlets": ms["distinct_outlets"],
        "outlets": [{**o, "share": round(o["links"] / media_total, 4) if media_total else None}
                    for o in outlets[:10]],
        "links": [{"url": lk["url"], "domain": lk["domain"], "outlet": lk["outlet"],
                   "scope": lk["outlet_scope"], "shares": lk["shares"],
                   "first_shared": lk["first_shared"][:10], "last_shared": lk["last_shared"][:10]}
                  for lk in ms["links"][:8]],
        "note": ms["note"],
    }
    return media_outlets, media_data


def build(con, chat_id: int, d_from: str | None = None, d_to: str | None = None, *,
          include_authors: bool = False, include_stickers: bool = True, title: str | None = None,
          hide_phones: bool = False, exclude_private_links: bool = False,
          exclude_stickers: set[str] | None = None,
          group_stickers_by_author: set[str] | None = None,
          spam_sticker_authors: set[str] | None = None) -> dict:
    """Calcula todos los datos agregados del Wrapped para un chat y rango."""
    s = stats.compute(con, chat_id, d_from, d_to)
    totals = s["totals"]
    msgs = totals["participant_messages"]

    clean_title = (title or "").strip()[:120] or s["chat"]["name"]
    badge, period_span = _period_badge(s)

    peak_day = None
    if s["daily"]:
        d = max(s["daily"], key=lambda r: (r["messages"], r["day"]))
        dt = datetime.strptime(d["day"], "%Y-%m-%d")
        peak_day = {**d, "label": f"{dates.WEEKDAYS[dt.weekday()].capitalize()} {fmt_day(d['day'], year=True)}"}

    peak_month = None
    if s["monthly"]:
        m = max(s["monthly"], key=lambda r: (r["messages"], r["month"]))
        y, mo = int(m["month"][:4]), int(m["month"][5:7])
        peak_month = {**m, "label": f"{MONTHS[mo - 1].capitalize()} {y}"}

    streak = _longest_streak(s["daily"])
    dayparts = _dayparts(s["hour"], msgs)
    peak_weekday_idx = max(range(7), key=lambda i: s["weekday"][i]) if msgs else None
    peak_weekday = ({"index": peak_weekday_idx, "label": WEEKDAYS_SUN[peak_weekday_idx],
                     "messages": s["weekday"][peak_weekday_idx],
                     "share": round(s["weekday"][peak_weekday_idx] / msgs, 4)}
                    if peak_weekday_idx is not None else None)

    # Enlaces, medios de comunicación y documentos compartidos.
    top_domains = _canonical_domains(con, chat_id, d_from, d_to, limit=10, exclude_private=exclude_private_links)
    link_ecosystem, ai_tech_domains = _link_breakdown(con, chat_id, d_from, d_to, exclude_private=exclude_private_links)
    media_outlets, media_data = _media_blocks(con, chat_id, d_from, d_to)
    all_links = resources.links(con, chat_id, d_from, d_to)
    repeated_links = sorted(
        (lk for lk in all_links if lk["shares"] >= 2 and not (exclude_private_links and _is_private_domain(lk["domain"]))),
        key=lambda x: (-x["shares"], x["last_shared"]),
    )[:6]
    top_links = [{"url": lk["url"], "domain": canonical_domain(lk["domain"]), "shares": lk["shares"],
                  "first_shared": lk["first_shared"][:10], "last_shared": lk["last_shared"][:10]}
                 for lk in repeated_links]

    docs, unnamed_docs = resources.documents(con, chat_id, d_from, d_to)
    docs.sort(key=lambda x: (-x["shares"], x["last_shared"]))
    # Evita incluir párrafos de mensajes, notas de voz .ogg/.opus o nombres UUID sin título legible.
    clean_docs = [
        doc for doc in docs
        if len(doc["title"]) <= 90 and ". " not in doc["title"]
        and not doc["title"].lower().endswith((".ogg", ".opus", ".m4a"))
        and not _UUID_TITLE_RE.match(doc["title"].strip())
    ]
    top_documents = [{"title": doc["title"], "shares": doc["shares"],
                      "versions": len(doc["versions"]), "last_shared": doc["last_shared"][:10]}
                     for doc in clean_docs[:5]]

    # Stickers: imágenes embebidas como data URI si include_stickers está activo.
    excluded = {p.lower() for p in (exclude_stickers or set()) if p}
    grouped_authors = {_clean_author_label(a).casefold() for a in (group_stickers_by_author or set()) if a.strip()}
    spam_authors = {_clean_author_label(a).casefold() for a in (spam_sticker_authors or set()) if a.strip()}
    # Al agrupar o filtrar spam por autor se amplía la ventana (manteniendo un tope seguro bajo el límite de parámetros SQLite).
    st_limit = 500 if (spam_authors or grouped_authors) else (TOP_STICKERS_LIMIT + len(excluded) + 30)
    st = stickers.ranking(con, chat_id, d_from, d_to, limit=st_limit)
    author_kinds = {r["id"]: r["kind"] for r in con.execute("SELECT id, kind FROM authors WHERE chat_id=?", (chat_id,))}

    def keep_sender(entry: dict) -> dict | None:
        if hide_phones and _is_phone_author(entry["label"], author_kinds.get(entry.get("author_id"))):
            return None
        return {**entry, "label": _clean_author_label(entry["label"])} if hide_phones else entry

    def make_sticker_entry(it: dict) -> dict:
        data_uri = None
        if include_stickers:
            raw = stickers.image(con, it["sha256"])
            if raw:
                data_uri = "data:image/webp;base64," + base64.b64encode(raw).decode("ascii")
        senders_clean = [s_clean for s_raw in it["senders"] if (s_clean := keep_sender(s_raw))] if include_authors else []
        return {
            "sha256": it["sha256"],
            "times": it["times"],
            "first_day": it["first_ts"][:10],
            "last_day": it["last_ts"][:10],
            "data_uri": data_uri,
            "senders": senders_clean,
        }

    sticker_items = []
    pack_buckets: dict[str, dict] = {}
    filtered_spam: list[dict] = []
    for it in st["items"]:
        if any(it["sha256"].startswith(pref) for pref in excluded):
            continue
        sole_author = _clean_author_label(it["senders"][0]["label"]).casefold() if len(it["senders"]) == 1 else None
        if spam_authors and sole_author in spam_authors:
            filtered_spam.append(make_sticker_entry(it))
            continue
        # Si un autor está en `group_stickers_by_author` y es el único remitente del sticker, se agrupa en un solo pack expandible.
        sole_key = sole_author if (grouped_authors and sole_author in grouped_authors) else None
        if sole_key is not None:
            entry = make_sticker_entry(it)
            bucket = pack_buckets.get(sole_key)
            if bucket is None:
                if len(sticker_items) >= TOP_STICKERS_LIMIT:
                    continue
                bucket = {
                    **entry,
                    "pack_label": f"Pack · {_clean_author_label(it['senders'][0]['label'])}" if include_authors else "Pack temático",
                    "pack": [entry],
                }
                pack_buckets[sole_key] = bucket
                sticker_items.append(bucket)
            else:
                bucket["times"] += entry["times"]
                bucket["first_day"] = min(bucket["first_day"], entry["first_day"])
                bucket["last_day"] = max(bucket["last_day"], entry["last_day"])
                if bucket["senders"] and entry["senders"]:
                    bucket["senders"][0]["times"] += entry["senders"][0]["times"]
                bucket["pack"].append(entry)
            continue
        if len(sticker_items) >= TOP_STICKERS_LIMIT:
            continue
        sticker_items.append(make_sticker_entry(it))
    # Si un bucket agrupado terminó con solo 1 sticker, no hace falta marcarlo como pack.
    for b in pack_buckets.values():
        if len(b["pack"]) <= 1:
            b.pop("pack", None)
            b.pop("pack_label", None)

    spam_total_times = sum(x["times"] for x in filtered_spam)
    filtered_pack = ({
        "total_times": spam_total_times,
        "count": len(filtered_spam),
        "items": filtered_spam,
    } if filtered_spam else None)

    words, author_words = _word_metrics(con, chat_id, d_from, d_to, include_authors)

    # Mezcla de formatos de mensajes de participantes.
    media = s["media_by_kind"]
    formats = [
        {"label": "Con texto", "count": totals["messages_with_text"]},
        {"label": "Con enlaces", "count": totals["messages_with_links"]},
    ]
    for kind, label in MEDIA_LABELS.items():
        if media.get(kind, 0) > 0:
            formats.append({"label": label, "count": media[kind]})
    if totals["polls"] > 0:
        formats.append({"label": "Encuestas", "count": totals["polls"]})
    if totals["edited_messages"] > 0:
        formats.append({"label": "Editados", "count": totals["edited_messages"]})
    if totals["deleted_messages"] > 0:
        formats.append({"label": "Eliminados", "count": totals["deleted_messages"]})

    # Sección de autores: estrictamente opt-in; con hide_phones se omiten números de teléfono y se limpia '~ '.
    authors_top = None
    top_sticker_senders: list[dict] = []
    top_link_sharers: list[dict] = []
    awards: list[dict] = []
    if include_authors:
        raw_authors = stats.authors(con, chat_id, d_from, d_to)["authors"]
        if hide_phones:
            all_authors = [{**a, "label": _clean_author_label(a["label"])} for a in raw_authors if not _is_phone_author(a["label"], a.get("kind"))]
            st_senders = [c for x in st["senders"] if (c := keep_sender(x)) and _clean_author_label(c["label"]).casefold() not in spam_authors]
            extras = _author_extras(con, chat_id, d_from, d_to)
            extras["link_sharers"] = [c for x in extras["link_sharers"] if (c := keep_sender(x))]
            for k in ("night_owl", "poll_maker"):
                if extras[k]:
                    extras[k] = keep_sender(extras[k])
            author_words = [c for x in author_words if (c := keep_sender(x))]
        else:
            all_authors = raw_authors
            st_senders = [x for x in st["senders"] if _clean_author_label(x["label"]).casefold() not in spam_authors]
            extras = _author_extras(con, chat_id, d_from, d_to)
        authors_top = all_authors[:10]
        top_sticker_senders = st_senders[:5]
        top_link_sharers = extras["link_sharers"][:5]
        awards = _build_awards(all_authors, st_senders, extras, author_words)

    return {
        "title": clean_title,
        "chat_name": s["chat"]["name"],
        "timezone": s["chat"]["timezone"],
        "period_badge": badge,
        "period_span": period_span,
        "include_authors": include_authors,
        "include_stickers": include_stickers,
        "stats": s,
        "peak_day": peak_day,
        "peak_month": peak_month,
        "longest_streak": streak,
        "dayparts": dayparts,
        "peak_weekday": peak_weekday,
        "top_domains": top_domains,
        "link_ecosystem": link_ecosystem,
        "ai_tech_domains": ai_tech_domains,
        "media_outlets": media_outlets,
        "top_links": top_links,
        "media": media_data,
        "top_documents": top_documents,
        "documents_total": len(docs) + unnamed_docs,
        "stickers": {
            "sticker_messages": max(0, st["sticker_messages"] - spam_total_times),
            "with_image": max(0, st["with_image"] - spam_total_times),
            "distinct": max(0, st["distinct"] - len(filtered_spam)),
            "items": sticker_items,
            "senders": top_sticker_senders,
            "filtered_spam": filtered_pack,
        },
        "words": words,
        "formats": formats,
        "authors": authors_top,
        "top_link_sharers": top_link_sharers,
        "awards": awards,
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
    }


# ----------------------------------------------------------- gráficos SVG --

def _monthly_svg(monthly: list[dict], peak_month: dict | None) -> str:
    if not monthly:
        return '<div class="empty">Sin actividad mensual registrada en este período.</div>'
    mx = max(m["messages"] for m in monthly) or 1
    w, h, pad_x, top_pad = 740, 210, 14, 28
    plot_h = h - top_pad
    bw = (w - pad_x * 2) / len(monthly)
    peak_key = peak_month["month"] if peak_month else None

    out = [
        f'<svg viewBox="0 0 {w} {h + 36}" role="img" aria-label="Mensajes de participantes por mes">',
        '<defs>'
        '<linearGradient id="wg-bar" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#2ee59d"/><stop offset="100%" stop-color="#199e75"/></linearGradient>'
        '<linearGradient id="wg-peak" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#ff8c42"/><stop offset="100%" stop-color="#f7c948"/></linearGradient>'
        '<pattern id="wg-part" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
        '<rect width="6" height="6" fill="#1e3a38"/><rect width="3" height="6" fill="#2ee59d" fill-opacity="0.55"/></pattern>'
        '</defs>',
        f'<line x1="{pad_x}" y1="{h}" x2="{w - pad_x}" y2="{h}" stroke="rgba(244,242,236,0.16)"/>',
    ]
    bar_w = max(min(bw - 8, 46), 4)
    for i, m in enumerate(monthly):
        bh = max(4.0, m["messages"] / mx * (plot_h - 6))
        cx = pad_x + i * bw + bw / 2
        x = cx - bar_w / 2
        y = h - bh
        is_peak = m["month"] == peak_key and not m["partial"]
        fill = "url(#wg-part)" if m["partial"] else ("url(#wg-peak)" if is_peak else "url(#wg-bar)")
        tip = f"{month_label(m['month'])}: {_n(m['messages'])} mensajes" + (" (mes parcial)" if m["partial"] else "")
        out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="5" fill="{fill}">'
                   f'<title>{e(tip)}</title></rect>')
        if len(monthly) <= 16 or is_peak:
            val_fill = "#f7c948" if is_peak else "#d9e1e8"
            out.append(f'<text x="{cx:.1f}" y="{y - 6:.1f}" text-anchor="middle" font-size="11" '
                       f'font-weight="{"700" if is_peak else "500"}" fill="{val_fill}">{_n(m["messages"])}</text>')
        if len(monthly) <= 14 or i % max(1, len(monthly) // 10) == 0 or i == len(monthly) - 1:
            lbl = month_label(m["month"]) + ("*" if m["partial"] else "")
            out.append(f'<text x="{cx:.1f}" y="{h + 20}" text-anchor="middle" font-size="11" fill="#98a6b3">{e(lbl)}</text>')
    out.append("</svg>")
    return "".join(out)


def _heatmap_svg(weekday_hour: list[dict]) -> str:
    grid = {(r["weekday"], r["hour"]): r["messages"] for r in weekday_hour}
    mx = max(grid.values(), default=0)
    if mx == 0:
        return '<div class="empty">Sin distribución horaria en este período.</div>'
    left, top, cw, ch, gap = 42, 22, 24, 20, 4
    w = left + 24 * (cw + gap) + 6
    h = top + 7 * (ch + gap) + 26
    out = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Mapa de calor de actividad por día de la semana y hora">']
    for hr in range(0, 24, 3):
        x = left + hr * (cw + gap) + cw / 2
        out.append(f'<text x="{x:.1f}" y="13" text-anchor="middle" font-size="10" fill="#98a6b3">{hr:02d}h</text>')
    for ri, (wd_idx, wd_label) in enumerate(WEEKDAY_ROWS):
        y = top + ri * (ch + gap)
        out.append(f'<text x="{left - 8}" y="{y + 14}" text-anchor="end" font-size="11" fill="#98a6b3">{wd_label}</text>')
        for hr in range(24):
            val = grid.get((wd_idx, hr), 0)
            ratio = val / mx if mx else 0.0
            if val == 0:
                fill = "rgba(255,255,255,0.04)"
            elif ratio < 0.25:
                fill = "rgba(46,229,157,0.22)"
            elif ratio < 0.50:
                fill = "rgba(46,229,157,0.46)"
            elif ratio < 0.78:
                fill = "rgba(46,229,157,0.74)"
            else:
                fill = "#ff8c42"
            x = left + hr * (cw + gap)
            tip = f"{WEEKDAYS_SUN[wd_idx]} {hr:02d}:00 – {_n(val)} mensajes"
            out.append(f'<rect x="{x}" y="{y}" width="{cw}" height="{ch}" rx="4" fill="{fill}"><title>{e(tip)}</title></rect>')
    # Leyenda compacta al pie
    ly = top + 7 * (ch + gap) + 14
    out.append(f'<text x="{left}" y="{ly}" font-size="10" fill="#98a6b3">Menos</text>')
    swatches = ("rgba(255,255,255,0.06)", "rgba(46,229,157,0.22)", "rgba(46,229,157,0.46)", "rgba(46,229,157,0.74)", "#ff8c42")
    for i, col in enumerate(swatches):
        out.append(f'<rect x="{left + 38 + i * 18}" y="{ly - 9}" width="14" height="10" rx="3" fill="{col}"/>')
    out.append(f'<text x="{left + 38 + len(swatches) * 18 + 6}" y="{ly}" font-size="10" fill="#98a6b3">Más (pico en naranja)</text>')
    out.append("</svg>")
    return "".join(out)


def _concentration_svg(curve: list[dict], half_rank: int | None) -> str:
    if len(curve) < 2:
        return ""
    w, h, pad_l, pad_r, pad_t, pad_b = 720, 175, 42, 18, 16, 28
    pw, ph = w - pad_l - pad_r, h - pad_t - pad_b
    n_tot = len(curve)
    pts = []
    for pt in curve:
        x = pad_l + (pt["rank"] / n_tot) * pw
        y = pad_t + (1 - (pt["share"] or 0)) * ph
        pts.append((x, y))
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"{pad_l},{pad_t + ph} {poly} {pad_l + pw:.1f},{pad_t + ph}"
    y50 = pad_t + 0.5 * ph
    half_mark = ""
    if half_rank is not None and 1 <= half_rank <= n_tot:
        hx, hy = pts[half_rank - 1]
        half_mark = (f'<line x1="{hx:.1f}" y1="{hy:.1f}" x2="{hx:.1f}" y2="{pad_t + ph}" '
                     f'stroke="#ff8c42" stroke-dasharray="4 3"/>'
                     f'<circle cx="{hx:.1f}" cy="{hy:.1f}" r="5" fill="#ff8c42"/>')
    return (
        f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Curva acumulada de mensajes por cantidad de participantes">'
        '<defs><linearGradient id="wg-area" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#4cc9f0" stop-opacity="0.38"/>'
        '<stop offset="100%" stop-color="#4cc9f0" stop-opacity="0.02"/></linearGradient></defs>'
        f'<line x1="{pad_l}" y1="{y50:.1f}" x2="{w - pad_r}" y2="{y50:.1f}" stroke="rgba(244,242,236,0.16)" stroke-dasharray="4 4"/>'
        f'<text x="{pad_l - 6}" y="{y50 + 4:.1f}" text-anchor="end" font-size="10" fill="#98a6b3">50%</text>'
        f'<text x="{pad_l - 6}" y="{pad_t + 4}" text-anchor="end" font-size="10" fill="#98a6b3">100%</text>'
        f'<polygon points="{area}" fill="url(#wg-area)"/>'
        f'<polyline points="{poly}" fill="none" stroke="#4cc9f0" stroke-width="2.5" stroke-linejoin="round"/>'
        f'{half_mark}'
        f'<text x="{pad_l}" y="{h - 6}" font-size="10" fill="#98a6b3">1</text>'
        f'<text x="{w - pad_r}" y="{h - 6}" text-anchor="end" font-size="10" fill="#98a6b3">{_n(n_tot)} identificadores</text>'
        '</svg>'
    )


# ----------------------------------------------------------- secciones HTML --

def _safe_href(url: str) -> str | None:
    return url if url.startswith(("https://", "http://")) else None


def _short_url(url: str, max_len: int = 72) -> str:
    clean = url.split("://", 1)[-1]
    return clean if len(clean) <= max_len else clean[: max_len - 1] + "…"


def _section_pulse(r: dict) -> str:
    s = r["stats"]
    t, a = s["totals"], s["averages"]
    boxes = []
    if r["peak_month"]:
        pm = r["peak_month"]
        boxes.append(("Mes más activo", pm["label"],
                      f"{_n(pm['messages'])} mensajes · {_n(pm['authors'])} activos"
                      + (" (mes parcial)" if pm["partial"] else "")))
    if r["peak_day"]:
        pd = r["peak_day"]
        boxes.append(("Día más encendido", pd["label"],
                      f"{_n(pd['messages'])} mensajes · {_n(pd['authors'])} participantes"))
    if r["longest_streak"]:
        st = r["longest_streak"]
        boxes.append(("Racha más larga", f"{_n(st['days'])} día{'s' if st['days'] != 1 else ''} seguidos",
                      f"{fmt_day(st['start'])} → {fmt_day(st['end'])}"))
    if a["per_day"] is not None:
        boxes.append(("Ritmo diario", f"{_d(a['per_day'])} msgs / día",
                      f"{_n(t['silent_days'])} días sin mensajes de {_n(t['conversation_days'])}"))
    hi_html = "".join(
        f'<div class="hi-box"><div class="tag">{e(tag)}</div><div class="val num">{e(val)}</div><div class="det">{e(det)}</div></div>'
        for tag, val, det in boxes
    )
    partial_note = ('<p class="chart-note">* Las barras rayadas son meses parciales (no cubiertos de principio a fin) '
                    'y no se comparan con meses completos.</p>'
                    if any(m["partial"] for m in s["monthly"]) else "")
    return f"""<section id="pulso" class="slide accent-coral span-2">
  <div class="kicker">01 · El pulso del período</div>
  <h2 class="slide-title">Cómo respiró la conversación mes a mes</h2>
  <p class="slide-lead">Actividad visible de participantes a lo largo del rango elegido, con picos y rachas calculados por día calendario.</p>
  <div class="highlights">{hi_html}</div>
  <div class="chart-wrap">{_monthly_svg(s['monthly'], r['peak_month'])}{partial_note}</div>
</section>"""


def _section_schedule(r: dict) -> str:
    s = r["stats"]
    a = s["averages"]
    pw = r["peak_weekday"]
    peak_dp = max(r["dayparts"], key=lambda x: x["messages"]) if r["dayparts"] else None
    boxes = []
    if pw:
        boxes.append(("Día favorito", pw["label"], f"{_n(pw['messages'])} mensajes ({_pct(pw['share'])})"))
    if a["peak_hour"] is not None:
        boxes.append(("Hora pico", f"{a['peak_hour']:02d}:00 – {a['peak_hour']:02d}:59",
                      f"{_n(a['peak_hour_messages'])} mensajes · {_d(a['peak_hour_per_day'])}/día en esa hora"))
    if peak_dp and peak_dp["messages"] > 0:
        boxes.append(("Franja dominante", peak_dp["label"], f"{peak_dp['span']} ({_pct(peak_dp['share'])})"))
    hi_html = "".join(
        f'<div class="hi-box"><div class="tag">{e(tag)}</div><div class="val num">{e(val)}</div><div class="det">{e(det)}</div></div>'
        for tag, val, det in boxes
    )
    dp_html = "".join(
        f'<div class="dp{" top" if peak_dp and dp["key"] == peak_dp["key"] and dp["messages"] > 0 else ""}">'
        f'<div class="name">{e(dp["label"])}</div><div class="hrs">{e(dp["span"])}</div>'
        f'<div class="pct num">{_pct(dp["share"])}</div><div class="cnt num">{_n(dp["messages"])} mensajes</div></div>'
        for dp in r["dayparts"]
    )
    return f"""<section id="horario" class="slide accent-sky span-2">
  <div class="kicker">02 · Reloj de la comunidad</div>
  <h2 class="slide-title">Cuándo se prende el chat</h2>
  <p class="slide-lead">Distribución por día de la semana y hora local ({e(r['timezone'])}).</p>
  <div class="highlights">{hi_html}</div>
  <div class="chart-wrap">{_heatmap_svg(s['weekday_hour'])}</div>
  <div class="dayparts">{dp_html}</div>
</section>"""


def _section_sources(r: dict) -> str:
    t = r["stats"]["totals"]
    doms = r["top_domains"]
    if doms:
        mx = max(d["links"] for d in doms) or 1
        top_dom = doms[0]
        lead = (f"Se compartieron {_n(t['total_links'])} enlaces hacia {_n(t['distinct_domains'])} dominios distintos. "
                f"La fuente más usada fue {top_dom['domain']} ({_n(top_dom['links'])} enlaces, {_pct(top_dom['share'])}).")
        bars = "".join(
            f'<div class="bar-row"><span class="bar-rank">#{i}</span>'
            f'<span class="bar-name" title="{e(d["domain"])}">{e(d["domain"])}</span>'
            f'<div class="bar-track"><div class="bar-fill" style="width:{max(2, round(d["links"] / mx * 100, 1))}%"></div></div>'
            f'<span class="bar-val num"><b>{_n(d["links"])}</b> · {_n(d["messages"])} msgs</span></div>'
            for i, d in enumerate(doms, start=1)
        )
        bars_block = f'<div class="bars">{bars}</div>'
    else:
        lead = "No se encontraron enlaces en los mensajes de este período."
        bars_block = '<div class="empty">Sin enlaces registrados en el período.</div>'

    links_block = ""
    if r["top_links"]:
        items = []
        for lk in r["top_links"]:
            href = _safe_href(lk["url"])
            label = e(_short_url(lk["url"]))
            link_el = (f'<a href="{e(href, quote=True)}" target="_blank" rel="noopener noreferrer">{label}</a>'
                       if href else f"<span>{label}</span>")
            items.append(f'<li class="ref-item">{link_el}<span class="ref-meta">'
                         f'<span class="badge-count num">{_n(lk["shares"])}×</span> · {e(lk["domain"])}</span></li>')
        links_block = '<div class="subhead">Enlaces más reenviados</div><ul class="ref-list">' + "".join(items) + "</ul>"

    docs_block = ""
    if r["top_documents"]:
        doc_items = "".join(
            f'<li class="ref-item"><span>{e(doc["title"])}</span>'
            f'<span class="ref-meta"><span class="badge-count num">{_n(doc["shares"])}×</span>'
            f'{" · " + str(doc["versions"]) + " versiones" if doc["versions"] > 1 else ""}</span></li>'
            for doc in r["top_documents"]
        )
        docs_block = (f'<div class="subhead">Documentos compartidos ({_n(r["documents_total"])} en total)</div>'
                      f'<ul class="ref-list">{doc_items}</ul>')

    curators_block = ""
    if r["include_authors"] and r["top_link_sharers"]:
        mx_c = max(c["links"] for c in r["top_link_sharers"]) or 1
        c_bars = "".join(
            f'<div class="bar-row"><span class="bar-rank">#{i}</span>'
            f'<span class="bar-name">{e(c["label"])}</span>'
            f'<div class="bar-track"><div class="bar-fill coral" style="width:{max(2, round(c["links"] / mx_c * 100, 1))}%"></div></div>'
            f'<span class="bar-val num"><b>{_n(c["links"])}</b> enlaces</span></div>'
            for i, c in enumerate(r["top_link_sharers"], start=1)
        )
        curators_block = f'<div class="subhead">Quiénes compartieron más enlaces</div><div class="bars">{c_bars}</div>'

    return f"""<section id="fuentes" class="slide span-2">
  <div class="kicker">03 · Fuentes y referencias</div>
  <h2 class="slide-title">De dónde salió lo que leyó la comunidad</h2>
  <p class="slide-lead">{e(lead)}</p>
  {bars_block}
  {links_block}
  {docs_block}
  {curators_block}
</section>"""


def _section_media(r: dict) -> str:
    m = r["media"]
    outlets = m["outlets"]
    cr_tag = ' <span class="scope-tag">CR</span>'
    if outlets:
        mx = max(o["links"] for o in outlets) or 1
        top = outlets[0]
        lead = (f"Se compartieron {_n(m['total_links'])} enlaces a {_n(m['distinct_outlets'])} medios de comunicación "
                f"distintos ({_n(m['distinct_links'])} artículos únicos), separados de redes sociales como X o YouTube. "
                f"El más citado fue {top['name']} ({_n(top['links'])} enlaces, {_pct(top['share'])}).")
        bars = "".join(
            f'<div class="bar-row"><span class="bar-rank">#{i}</span>'
            f'<span class="bar-name" title="{e(o["name"])} ({e(o["domain"])})">{e(o["name"])}'
            f'{cr_tag if o["scope"] == "cr" else ""}</span>'
            f'<div class="bar-track"><div class="bar-fill sky" style="width:{max(2, round(o["links"] / mx * 100, 1))}%"></div></div>'
            f'<span class="bar-val num"><b>{_n(o["links"])}</b> · {_n(o["messages"])} msgs</span></div>'
            for i, o in enumerate(outlets, start=1)
        )
        bars_block = f'<div class="bars">{bars}</div>'
    else:
        lead = "No se registraron enlaces a medios de comunicación del catálogo en este período."
        bars_block = '<div class="empty">Sin enlaces a medios de comunicación en el período.</div>'

    links_block = ""
    if m["links"]:
        items = []
        for lk in m["links"]:
            href = _safe_href(lk["url"])
            label = e(_short_url(lk["url"]))
            link_el = (f'<a href="{e(href, quote=True)}" target="_blank" rel="noopener noreferrer">{label}</a>'
                       if href else f"<span>{label}</span>")
            count_part = (f'<span class="badge-count num">{_n(lk["shares"])}×</span> · '
                          if lk["shares"] >= 2 else f'{e(fmt_day(lk["last_shared"]))} · ')
            scope_tag = ' <span class="scope-tag">CR</span>' if lk["scope"] == "cr" else ""
            items.append(f'<li class="ref-item">{link_el}<span class="ref-meta">'
                         f'{count_part}{e(lk["outlet"])}{scope_tag}</span></li>')
        links_block = '<div class="subhead">Enlaces a medios destacados</div><ul class="ref-list">' + "".join(items) + "</ul>"

    return f"""<section id="medios" class="slide accent-sky span-2">
  <div class="kicker">04 · Medios de comunicación</div>
  <h2 class="slide-title">Qué medios leyó la comunidad</h2>
  <p class="slide-lead">{e(lead)}</p>
  {bars_block}
  {links_block}
  <p class="chart-note">{e(m['note'])}</p>
</section>"""


def _sticker_img(it: dict, rank: int, mini: bool = False) -> str:
    if it["data_uri"]:
        return f'<img src="{it["data_uri"]}" alt="Sticker #{rank}">'
    if mini:
        return '<div class="sticker-placeholder">Sin imagen</div>'
    return '<div class="sticker-placeholder">Imagen no incrustada</div>'


def _section_stickers(r: dict) -> str:
    st = r["stickers"]
    total, with_img, distinct = st["sticker_messages"], st["with_image"], st["distinct"]
    missing = total - with_img
    lead = (f"{_n(total)} sticker{'s' if total != 1 else ''} enviados en el período · "
            f"{_n(with_img)} con imagen · {_n(distinct)} distintos.")
    notice = ""
    if missing > 0:
        notice = (f'<div class="notice">{_n(missing)} sticker{"s" if missing != 1 else ""} llegaron en una exportación sin archivos: '
                  f'cuentan en el total, pero solo entran al podio los que tienen imagen (.zip con archivos).</div>')
    elif total > 0 and not r["include_stickers"]:
        notice = '<div class="notice">Las imágenes de stickers se omitieron por configuración para mantener el archivo liviano.</div>'

    items = st["items"]
    body = ""
    if items:
        podium_cards = []
        for idx, it in enumerate(items[:3], start=1):
            who = ""
            if r["include_authors"] and it["senders"]:
                who = "<div class=\"sticker-sub\">" + e(", ".join(f"{s['label']} ({_n(s['times'])})" for s in it["senders"][:2])) + "</div>"
            podium_cards.append(
                f'<article class="sticker-card{" rank-1" if idx == 1 else ""}">'
                f'<span class="pos">#{idx}</span>'
                f'<div class="sticker-frame">{_sticker_img(it, idx)}</div>'
                f'<div class="sticker-times num">{_n(it["times"])}×</div>'
                f'{who}'
                f'<div class="sticker-sub">{e(it["first_day"])} → {e(it["last_day"])}</div>'
                '</article>'
            )
        body = '<div class="sticker-podium">' + "".join(podium_cards) + "</div>"
        if len(items) > 3:
            minis = "".join(
                f'<div class="sticker-mini">{_sticker_img(it, idx, mini=True)}'
                f'<b class="num">#{idx} · {_n(it["times"])}×</b>'
                f'<small>{e(it["first_day"])}</small></div>'
                for idx, it in enumerate(items[3:], start=4)
            )
            body += '<div class="sticker-grid">' + minis + "</div>"
    else:
        body = ('<div class="empty">No hay stickers con imagen en este período. '
                'Exportá el grupo «con archivos» (.zip) para ver el salón de la fama con sus imágenes.</div>')

    senders_block = ""
    if r["include_authors"] and st["senders"]:
        mx_s = max(x["times"] for x in st["senders"]) or 1
        s_bars = "".join(
            f'<div class="bar-row"><span class="bar-rank">#{i}</span>'
            f'<span class="bar-name">{e(x["label"])}</span>'
            f'<div class="bar-track"><div class="bar-fill violet" style="width:{max(2, round(x["times"] / mx_s * 100, 1))}%"></div></div>'
            f'<span class="bar-val num"><b>{_n(x["times"])}</b> stickers</span></div>'
            for i, x in enumerate(st["senders"], start=1)
        )
        senders_block = f'<div class="subhead">Quiénes mandaron más stickers</div><div class="bars">{s_bars}</div>'

    return f"""<section id="stickers" class="slide accent-gold span-2">
  <div class="kicker">05 · Salón de la fama</div>
  <h2 class="slide-title">Los stickers que definieron el chat</h2>
  <p class="slide-lead">{e(lead)}</p>
  {notice}
  {body}
  {senders_block}
</section>"""


def _section_formats(r: dict) -> str:
    w = r["words"]
    word_boxes = (
        f'<div class="highlights">'
        f'<div class="hi-box"><div class="tag">Palabras escritas</div><div class="val num">{_n(w["total_words"])}</div>'
        f'<div class="det">En {_n(w["text_messages"])} mensajes con texto</div></div>'
        f'<div class="hi-box"><div class="tag">Extensión promedio</div><div class="val num">{_d(w["avg_words"])} palabras</div>'
        f'<div class="det">Por mensaje con texto</div></div>'
        f'</div>'
    )
    chips = "".join(
        f'<div class="fmt-chip"><div class="v num">{_n(f["count"])}</div><div class="l">{e(f["label"])}</div></div>'
        for f in r["formats"] if f["count"] > 0
    ) or '<div class="empty">Sin mensajes de participantes en este período.</div>'
    return f"""<section id="formatos" class="slide accent-violet">
  <div class="kicker">06 · Anatomía del chat</div>
  <h2 class="slide-title">Cómo nos comunicamos</h2>
  <p class="slide-lead">Mezcla de formatos de los mensajes de participantes. Un mismo mensaje puede entrar en varias categorías (por ejemplo, texto con enlace).</p>
  {word_boxes}
  <div class="format-grid">{chips}</div>
</section>"""


def _section_voices(r: dict) -> str:
    s = r["stats"]
    c = s["concentration"]
    msgs = s["totals"]["participant_messages"]

    if r["include_authors"] and r["authors"]:
        top = r["authors"]
        podium = "".join(
            f'<article class="podium-card{" p1" if i == 1 else ""}">'
            f'<div class="medal">#{i}</div>'
            f'<div class="who">{e(a["label"])}</div>'
            f'<div class="cnt num">{_n(a["messages"])}</div>'
            f'<div class="meta num">{_pct(a["share"])} · {_n(a["active_days"])} días activos</div>'
            '</article>'
            for i, a in enumerate(top[:3], start=1)
        )
        rest_html = ""
        if len(top) > 3:
            mx = top[0]["messages"] or 1
            rows = "".join(
                f'<div class="bar-row"><span class="bar-rank">#{i}</span>'
                f'<span class="bar-name">{e(a["label"])}</span>'
                f'<div class="bar-track"><div class="bar-fill" style="width:{max(2, round(a["messages"] / mx * 100, 1))}%"></div></div>'
                f'<span class="bar-val num"><b>{_n(a["messages"])}</b> · {_pct(a["share"])}</span></div>'
                for i, a in enumerate(top[3:], start=4)
            )
            rest_html = f'<div class="subhead">Top 10 por volumen de mensajes</div><div class="bars">{rows}</div>'

        awards_html = ""
        if r["awards"]:
            cards = "".join(
                f'<div class="award"><div class="ak">{e(aw["kicker"])}</div>'
                f'<div class="awho">{e(aw["label"])}</div>'
                f'<div class="aval num">{e(aw["value"])}</div>'
                f'<div class="arule">{e(aw["rule"])}</div></div>'
                for aw in r["awards"]
            )
            awards_html = f'<div class="subhead">Destacados deterministas</div><div class="awards-grid">{cards}</div>'

        return f"""<section id="voces" class="slide span-2">
  <div class="kicker">07 · Voces del grupo</div>
  <h2 class="slide-title">Quiénes movieron la conversación</h2>
  <p class="slide-lead">Identificadores con más mensajes en el período. El volumen mide cantidad de mensajes, no calidad ni valor del aporte; un alias puede no equivaler a una persona única.</p>
  <div class="podium">{podium}</div>
  {rest_html}
  {awards_html}
</section>"""

    # Vista anónima por defecto: curva de participación sin exponer nombres ni teléfonos.
    half = c["half_rank"]
    boxes = [
        (f"Top {c['top5']['n']} más activos", _pct(c["top5"]["share"]),
         f"{_n(c['top5']['messages'])} de {_n(msgs)} mensajes"),
        (f"Top {c['top10']['n']} más activos", _pct(c["top10"]["share"]),
         f"{_n(c['top10']['messages'])} de {_n(msgs)} mensajes"),
    ]
    if half is not None:
        boxes.append(("Mitad de la conversación", f"{_n(half)} identificador{'es' if half != 1 else ''}",
                      "Escribieron al menos el 50 % de los mensajes"))
    hi_html = "".join(
        f'<div class="hi-box"><div class="tag">{e(tag)}</div><div class="val num">{e(val)}</div><div class="det">{e(det)}</div></div>'
        for tag, val, det in boxes
    )
    curve_svg = _concentration_svg(c["curve"], half)
    chart = f'<div class="chart-wrap">{curve_svg}</div>' if curve_svg else ""
    return f"""<section id="voces" class="slide">
  <div class="kicker">07 · Participación (modo sin nombres)</div>
  <h2 class="slide-title">Cómo se repartió la conversación</h2>
  <p class="slide-lead">Los identificadores de autor no se incluyeron en esta exportación. Si querés ver el podio y las menciones, activá la opción de incluir participantes en Community Lens.</p>
  <div class="highlights">{hi_html}</div>
  {chart}
</section>"""


def to_html(r: dict) -> str:
    """Renderiza el Wrapped como un único archivo HTML autocontenido y sin JavaScript."""
    s = r["stats"]
    t = s["totals"]
    active_pct = _pct(t["active_days"] / t["conversation_days"]) if t["conversation_days"] else "—"
    voices_label = "Voces" if r["include_authors"] else "Participación"
    brand_label = r["title"] if r["period_badge"] in r["title"] else f"{r['title']} · {r['period_badge']}"
    doc_title = r["title"] if "wrapped" in r["title"].casefold() else f"{r['title']} — Wrapped {r['period_badge']}"

    return f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(doc_title)}</title>
<style>{CSS}</style>
</head>
<body>
<input class="mode-radio" type="radio" name="wrapped-mode" id="mode-cards" checked>
<input class="mode-radio" type="radio" name="wrapped-mode" id="mode-poster">

<header class="topbar">
  <div class="topbar-inner">
    <div class="brand-pill"><span class="brand-dot" aria-hidden="true"></span><span>{e(brand_label)}</span></div>
    <nav class="nav-links" aria-label="Capítulos">
      <a href="#portada">Portada</a>
      <a href="#pulso">Pulso</a>
      <a href="#horario">Horario</a>
      <a href="#fuentes">Fuentes</a>
      <a href="#medios">Medios</a>
      <a href="#stickers">Stickers</a>
      <a href="#formatos">Formatos</a>
      <a href="#voces">{voices_label}</a>
    </nav>
    <div class="mode-switch" role="group" aria-label="Vista">
      <label for="mode-cards">Tarjetas</label>
      <label for="mode-poster">Póster</label>
    </div>
  </div>
</header>

<main class="deck">
  <section id="portada" class="slide hero span-2">
    <div class="hero-badges">
      <span class="pill hi">Community Wrapped · {e(r['period_badge'])}</span>
      <span class="pill">{e(r['period_span'])}</span>
      <span class="pill">Conteos deterministas · local</span>
    </div>
    <h1>{e(r['title'])}</h1>
    <p class="hero-sub">Un vistazo a todo lo que conversó, compartió y celebró la comunidad durante {e(r['period_span'])}.</p>
    <div class="hero-grid">
      <div class="stat-tile em"><div class="big num">{_n(t['participant_messages'])}</div><div class="lbl">Mensajes enviados</div><div class="sub">Sin avisos del sistema</div></div>
      <div class="stat-tile sk"><div class="big num">{_n(t['active_authors'])}</div><div class="lbl">Voces activas</div><div class="sub">Identificadores distintos</div></div>
      <div class="stat-tile co"><div class="big num">{_n(t['active_days'])}</div><div class="lbl">Días con chat</div><div class="sub">{e(active_pct)} de {_n(t['conversation_days'])} días</div></div>
      <div class="stat-tile go"><div class="big num">{_n(t['total_links'])}</div><div class="lbl">Enlaces compartidos</div><div class="sub">{_n(t['distinct_domains'])} dominios · {_n(r['stickers']['sticker_messages'])} stickers</div></div>
    </div>
  </section>

  {_section_pulse(r)}
  {_section_schedule(r)}
  {_section_sources(r)}
  {_section_media(r)}
  {_section_stickers(r)}
  {_section_formats(r)}
  {_section_voices(r)}

  <footer class="slide span-2">
    <div class="kicker">Transparencia y límites</div>
    <h2 class="slide-title">Cómo se calculó este Wrapped</h2>
    <ul class="limits">
      <li>Todas las cifras salen de consultas SQL deterministas sobre la exportación local de WhatsApp: ningún modelo de lenguaje intervino ni se envió texto fuera de la máquina.</li>
      <li>Este archivo no contiene mensajes ni citas de la conversación, no carga recursos externos y no ejecuta JavaScript.</li>
      <li>Un identificador de autor es un nombre o teléfono tal como aparece en la exportación: no equivale necesariamente a una persona única ni al total de miembros del grupo.</li>
      <li>El volumen de mensajes o stickers refleja actividad visible en el chat, nunca la calidad del aporte ni las conversaciones por privado.</li>
      <li>Las horas corresponden a la zona horaria configurada del grupo ({e(r['timezone'])}).</li>
    </ul>
    <div class="foot-meta">
      <span>Grupo: {e(r['chat_name'])}</span>
      <span>Generado el {e(r['generated_at'])} con Community Lens (local)</span>
    </div>
  </footer>
</main>
</body>
</html>"""


def _slug(text: str) -> str:
    s = re.sub(r"[^\w\-]+", "-", (text or "").lower(), flags=re.U).strip("-_")
    return s[:48] or "canal"


def _web_channel(con, r: dict, channel_label: str, stickers_dir: Path | None) -> dict:
    """Convierte el resultado de `build()` al formato público liviano (sin IDs internos ni teléfonos)."""
    s = r["stats"]

    def export_sticker_file(sha: str) -> str | None:
        if stickers_dir is None or not r["include_stickers"]:
            return None
        raw = stickers.image(con, sha)
        if not raw:
            return None
        fname = f"{sha[:16]}.webp"
        (stickers_dir / fname).write_bytes(raw)
        return f"stickers/{fname}"

    st_items = []
    for it in r["stickers"]["items"]:
        item_pub: dict = {
            "id": it["sha256"][:16],
            "src": export_sticker_file(it["sha256"]),
            "times": it["times"],
            "first_day": it["first_day"],
            "last_day": it["last_day"],
            "senders": [{"label": x["label"], "times": x["times"]} for x in it["senders"]],
        }
        if it.get("pack"):
            item_pub["pack_label"] = it.get("pack_label", "Pack")
            item_pub["pack"] = [
                {
                    "id": sub["sha256"][:16],
                    "src": export_sticker_file(sub["sha256"]),
                    "times": sub["times"],
                    "first_day": sub["first_day"],
                    "last_day": sub["last_day"],
                }
                for sub in it["pack"]
            ]
        st_items.append(item_pub)
    authors_pub = ([
        {"label": a["label"], "messages": a["messages"], "share": a["share"], "active_days": a["active_days"]}
        for a in r["authors"]
    ] if r["authors"] else None)
    return {
        "id": _slug(channel_label),
        "label": channel_label,
        "timezone": r["timezone"],
        "period_badge": r["period_badge"],
        "period_span": r["period_span"],
        "include_authors": r["include_authors"],
        "totals": s["totals"],
        "averages": s["averages"],
        "peak_day": r["peak_day"],
        "peak_month": r["peak_month"],
        "longest_streak": r["longest_streak"],
        "peak_weekday": r["peak_weekday"],
        "monthly": s["monthly"],
        "weekday": s["weekday"],
        "hour": s["hour"],
        "weekday_hour": s["weekday_hour"],
        "dayparts": r["dayparts"],
        "concentration": s["concentration"],
        "top_domains": r["top_domains"],
        "link_ecosystem": r["link_ecosystem"],
        "ai_tech_domains": r["ai_tech_domains"],
        "media_outlets": r["media_outlets"],
        "top_links": r["top_links"],
        "media": r["media"],
        "top_documents": [],
        "documents_total": r["documents_total"],
        "stickers": {
            "sticker_messages": r["stickers"]["sticker_messages"],
            "with_image": r["stickers"]["with_image"],
            "distinct": r["stickers"]["distinct"],
            "items": st_items,
            "senders": [{"label": x["label"], "times": x["times"]} for x in r["stickers"]["senders"]],
            "filtered_spam": ({
                "total_times": r["stickers"]["filtered_spam"]["total_times"],
                "count": r["stickers"]["filtered_spam"]["count"],
                "items": [
                    {
                        "id": sub["sha256"][:16],
                        "src": export_sticker_file(sub["sha256"]),
                        "times": sub["times"],
                        "first_day": sub["first_day"],
                        "last_day": sub["last_day"],
                    }
                    for sub in r["stickers"]["filtered_spam"]["items"]
                ],
            } if r["stickers"].get("filtered_spam") else None),
        },
        "words": r["words"],
        "formats": r["formats"],
        "authors": authors_pub,
        "top_link_sharers": [{"label": x["label"], "links": x["links"], "messages": x["messages"]} for x in r["top_link_sharers"]],
        "awards": r["awards"],
    }


def export_web_bundle(con, channel_specs: list[dict], out_dir: Path, *, title: str, community: str = "",
                      subtitle: str = "",
                      d_from: str | None = None, d_to: str | None = None,
                      include_authors: bool = False, include_stickers: bool = True,
                      exclude_stickers: set[str] | None = None,
                      group_stickers_by_author: set[str] | None = None,
                      spam_sticker_authors: set[str] | None = None,
                      cta_body: str = "", cta_whatsapp: str = "", cta_site: str = "") -> dict:
    """Exporta `data/wrapped.json` + `stickers/*.webp` sanitizados para una app web estática.
    Oculta siempre números de teléfono y enlaces de dominios privados (Zoom, Meet, WhatsApp, Docs)."""
    out_dir = Path(out_dir)
    data_dir = out_dir / "data"
    stickers_dir = out_dir / "stickers"
    data_dir.mkdir(parents=True, exist_ok=True)
    if include_stickers:
        stickers_dir.mkdir(parents=True, exist_ok=True)

    channels = []
    for spec in channel_specs:
        r = build(con, spec["chat_id"], d_from, d_to,
                  include_authors=include_authors, include_stickers=include_stickers, title=title,
                  hide_phones=True, exclude_private_links=True, exclude_stickers=exclude_stickers,
                  group_stickers_by_author=group_stickers_by_author,
                  spam_sticker_authors=spam_sticker_authors)
        channels.append(_web_channel(con, r, spec["label"], stickers_dir if include_stickers else None))

    comm = community.strip()
    cta_headline = f"¿Todavía no sos parte de {comm}?" if comm else "¿Querés sumarte a la comunidad?"
    payload = {
        "schema_version": 1,
        "community": comm,
        "title": title,
        "subtitle": subtitle.strip(),
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "cta": {
            "headline": cta_headline,
            "body": cta_body.strip(),
            "whatsapp_url": cta_whatsapp,
            "site_url": cta_site,
        },
        "channels": channels,
    }
    (data_dir / "wrapped.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def _scrub_private_urls(text: str) -> str:
    """Reemplaza enlaces a dominios privados (invitaciones, reuniones, docs) por un marcador neutro."""
    from urllib.parse import urlsplit

    def repl(m: re.Match) -> str:
        url = m.group(0)
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            return url
        return "[enlace privado]" if _is_private_domain(host) else url

    return _URL_IN_TEXT_RE.sub(repl, text)


def export_pseudonymized_context(con, chat_id: int, out_path: Path, d_from: str | None = None, d_to: str | None = None) -> dict:
    """Exporta el historial seudonimizado (P01, P02…) y métricas agregadas a un archivo local para análisis.
    Rechaza rutas dentro de carpetas públicas (`public/` o `dist/`) y remueve enlaces de dominios privados."""
    from . import newspaper

    out_path = Path(out_path)
    if any(part.lower() in ("public", "dist") for part in out_path.resolve().parts):
        raise ValueError("No se puede exportar el historial seudonimizado dentro de una carpeta pública (public/ o dist/).")

    r = build(con, chat_id, d_from, d_to, include_authors=False, include_stickers=False, exclude_private_links=True)
    s = r["stats"]
    p = s["period"]
    lo = d_from or p["first_day"] or "1970-01-01"
    hi = d_to or p["last_day"] or "2999-12-31"
    msgs = [{**m, "text": _scrub_private_urls(m["text"])} for m in newspaper.transcript(con, chat_id, lo, hi)]
    t = s["totals"]
    header = [
        f"# Contexto seudonimizado — {r['chat_name']}",
        f"Período: {r['period_span']} ({r['timezone']})",
        f"Mensajes de participantes: {t['participant_messages']} | Voces activas: {t['active_authors']} | Días activos: {t['active_days']}/{t['conversation_days']}",
        f"Enlaces compartidos: {t['total_links']} ({t['distinct_domains']} dominios) | Stickers: {r['stickers']['sticker_messages']}",
        "Top 10 fuentes: " + ", ".join(f"{d['domain']} ({d['links']})" for d in r["top_domains"]),
        "Aviso: autores seudonimizados como P01, P02…; teléfonos, correos, menciones, enlaces privados y nombres de perfil completos fueron removidos (un nombre de pila aislado dentro de una frase podría permanecer).",
        "",
        "## Historial seudonimizado",
    ]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(header) + "\n" + newspaper.transcript_text(msgs) + "\n"
    out_path.write_text(text, encoding="utf-8")
    return {"path": str(out_path), "messages": len(msgs), "chars": len(text)}

