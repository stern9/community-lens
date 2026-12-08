"""Biblioteca de recursos: documentos y enlaces compartidos en un chat.

Responde "¿dónde está ese archivo y cuál es la última versión?" sin leer el historial.
Es determinista: agrupa por nombre de archivo tal como figura en la exportación, o por la identidad del enlace.
El archivo en sí no está en el TXT; aquí solo consta que se compartió, cuándo y por quién.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

_EXT = re.compile(r"\.(pdf|docx?|xlsx?|pptx?|md|txt|csv|zip|key|pages|numbers|json|html?|epub|png|jpe?g)$", re.I)
_COPY = re.compile(r"\s*\(\d+\)$")                       # "informe (1).pdf": copia descargada
_VERSION = re.compile(r"(?:^|[-_ .])v(?:er(?:si[oó]n)?)?[-_ .]?(\d+(?:[._]\d+)*)$", re.I)
_SEP = re.compile(r"[-_\s]+")


# ---------------------------------------------------------------- enlaces --
# Qué es "el mismo enlace" se define acá y en ningún otro lado. Recursos, el periódico y las páginas
# guardadas (tabla pages) agrupan por link_key() y muestran clean_url().
# Parámetros de seguimiento: no cambian la página y varios identifican a quien compartió el enlace (igsh, si, rcm, xmt,
# u_code…), así que no se muestran ni se publican. Los nombres van en minúsculas; se comparan sin distinguirlas.
_TRACKING_PREFIX = "utm_"
_TRACKING = {"fbclid", "gclid", "dclid", "gbraid", "wbraid", "msclkid", "yclid", "twclid", "mc_cid", "mc_eid", "_hsenc", "_hsmi",
             "mkt_tok", "igsh", "igshid"}
# Los que solo son de seguimiento en ciertos sitios: en otro sitio, "si" o "t" pueden ser parte de la dirección.
_TRACKING_BY_SITE = {
    ("youtube.com", "youtu.be", "spotify.com", "spotify.link"): {"si", "feature", "pp"},
    ("x.com", "twitter.com"): {"s", "t", "ref_src", "ref_url"},
    ("facebook.com", "fb.watch"): {"mibextid", "rdid", "__cft__[0]", "__cft__%5b0%5d", "__tn__", "sfnsn"},
    ("tiktok.com",): {"_r", "_t", "is_from_webapp", "sender_device", "web_id", "share_app_id", "share_item_id", "share_link_id",
                      "tt_from", "u_code", "user_id", "checksum", "sec_user_id", "social_share_type", "timestamp"},
    ("linkedin.com", "lnkd.in"): {"rcm", "trk", "trackingid", "lipi", "midtoken", "midsig", "trkemail", "originalsubdomain"},
    ("threads.net", "threads.com"): {"xmt", "slof"},
}
_HOST_PREFIXES = ("www.", "m.", "mobile.")


def _is_tracking(name: str, host: str) -> bool:
    name = name.lower()
    if name.startswith(_TRACKING_PREFIX) or name in _TRACKING:
        return True
    host = host.lower()
    return any(name in names for sites, names in _TRACKING_BY_SITE.items() if any(host == s or host.endswith("." + s) for s in sites))


def _without_tracking(query: str, host: str) -> str:
    return "&".join(part for part in query.split("&") if part and not _is_tracking(part.partition("=")[0], host))


def clean_url(url: str) -> str:
    """La URL tal como se compartió, sin parámetros de seguimiento (en cualquier posición). Es la que se muestra, se abre y
    se publica."""
    head, sep, fragment = url.partition("#")
    base, mark, query = head.partition("?")
    if not mark:
        return url
    try:
        host = urlsplit(base if "://" in base else "//" + base).hostname or ""
    except ValueError:
        host = ""
    query = _without_tracking(query, host)
    return base + ("?" + query if query else "") + sep + fragment


def link_key(url: str) -> str:
    """Identidad de un enlace: dos URLs con la misma clave son el mismo enlace.
    No distingue mayúsculas en el dominio, prefijos www./m./mobile., puerto por defecto, barra final ni parámetros de
    seguimiento.
    Es una clave para agrupar, no una dirección: no se abre ni se muestra."""
    try:
        parts = urlsplit(url if "://" in url else "//" + url)
        host, port = parts.hostname or "", parts.port
    except ValueError:  # dirección mal formada: se compara tal cual
        return url.rstrip("/")
    for prefix in _HOST_PREFIXES:
        if host.startswith(prefix) and "." in host[len(prefix):]:
            host = host[len(prefix):]
    if (parts.scheme.lower(), port) in (("https", 443), ("http", 80)):
        port = None
    query = _without_tracking(parts.query, host)
    return ((parts.scheme.lower() + "://" if parts.scheme else "") + host + (f":{port}" if port else "") + parts.path.rstrip("/")
            + ("?" + query if query else "") + ("#" + parts.fragment if parts.fragment else ""))


def split_name(name: str) -> tuple[str, str, tuple[int, ...] | None]:
    """'Guia-Demo-Manual-v1_6.pdf' → ('guia demo manual', 'Guia-Demo-Manual', (1, 6))."""
    stem = _COPY.sub("", _EXT.sub("", name.strip()))
    version = None
    m = _VERSION.search(stem)
    if m and m.start() > 0:
        version = tuple(int(x) for x in re.split(r"[._]", m.group(1)))
        stem = stem[: m.start()]
    title = stem.strip(" -_.") or name.strip()
    return _SEP.sub(" ", title).casefold().strip(), title, version


def _where(chat_id: int, d_from: str | None, d_to: str | None) -> tuple[str, list]:
    w, p = ["m.chat_id = ?", "m.record_type = 'message'"], [chat_id]
    if d_from:
        w.append("substr(m.ts_local,1,10) >= ?"); p.append(d_from)
    if d_to:
        w.append("substr(m.ts_local,1,10) <= ?"); p.append(d_to)
    return " AND ".join(w), p


def documents(con, chat_id: int, d_from: str | None = None, d_to: str | None = None) -> tuple[list[dict], int]:
    where, p = _where(chat_id, d_from, d_to)
    rows = con.execute(
        f"""SELECT m.id, m.ts_local, m.content_text, COALESCE(ca.display_label, a.display_label, m.author_raw) author
            FROM messages m LEFT JOIN authors a ON a.id = m.author_id LEFT JOIN authors ca ON ca.id = a.canonical_id
            WHERE {where} AND m.media_kind = 'document' ORDER BY m.seq""", p).fetchall()
    groups: dict[str, dict] = {}
    unnamed = 0
    for r in rows:
        name = (r["content_text"] or "").split("\n", 1)[0].strip()
        if not name:
            unnamed += 1  # el exportador no conservó el nombre del archivo
            continue
        key, title, version = split_name(name)
        g = groups.setdefault(key, {"title": title, "shares": []})
        g["shares"].append({"message_id": r["id"], "name": name, "ts_local": r["ts_local"], "author": r["author"],
                            "version": ".".join(map(str, version)) if version else None, "_v": version or ()})
    out = []
    for key, g in groups.items():
        shares = g["shares"]
        # Una "versión" = un nombre de archivo distinto; se queda con su envío más reciente.
        by_name: dict[str, dict] = {}
        for s in shares:
            cur = by_name.get(s["name"])
            by_name[s["name"]] = {**s, "times_shared": (cur["times_shared"] if cur else 0) + 1,
                                  "first_shared": cur["first_shared"] if cur else s["ts_local"]}
        versions = sorted(by_name.values(), key=lambda s: (s["_v"], s["ts_local"]), reverse=True)
        latest = versions[0]
        newest_share = max(shares, key=lambda s: s["ts_local"])
        out.append({
            "kind": "document", "key": key, "title": g["title"],
            "shares": len(shares), "first_shared": min(s["ts_local"] for s in shares), "last_shared": newest_share["ts_local"],
            "sharers": sorted({s["author"] for s in shares if s["author"]}),
            "latest": _pub(latest),
            "versions": [_pub(v) for v in versions],
            "has_versions": any(v["_v"] for v in versions),
            # Si lo último que se envió no es la versión más alta, alguien reenvió una versión vieja.
            "latest_is_most_recent": newest_share["name"] == latest["name"],
        })
    return out, unnamed


def _pub(s: dict) -> dict:
    return {"message_id": s["message_id"], "name": s["name"], "version": s["version"], "ts_local": s["ts_local"],
            "author": s["author"], "times_shared": s["times_shared"], "first_shared": s["first_shared"]}


# --------------------------------------------------- medios de comunicación --
# Catálogo determinista de medios periodísticos (prensa de Costa Rica + medios internacionales de
# noticias, economía y tecnología/IA). Excluye redes sociales (X, YouTube, Instagram, TikTok, etc.).
# Cada entrada es dominio_canónico -> (nombre_visible, ámbito: "cr" | "intl").
MEDIA_CATALOG_NOTE = (
    "Catálogo fijo de medios de prensa de Costa Rica e internacionales de noticias y tecnología; "
    "excluye redes sociales (X, YouTube, Instagram, LinkedIn, etc.)."
)

MEDIA_OUTLETS: dict[str, tuple[str, str]] = {
    # Costa Rica y Centroamérica
    "nacion.com": ("La Nación", "cr"),
    "crhoy.com": ("CRHoy", "cr"),
    "delfino.cr": ("Delfino.cr", "cr"),
    "semanariouniversidad.com": ("Semanario Universidad", "cr"),
    "elfinancierocr.com": ("El Financiero", "cr"),
    "teletica.com": ("Teletica", "cr"),
    "repretel.com": ("Repretel", "cr"),
    "larepublica.net": ("La República", "cr"),
    "ameliarueda.com": ("AmeliaRueda.com", "cr"),
    "observador.cr": ("El Observador", "cr"),
    "monumental.co.cr": ("Noticias Monumental", "cr"),
    "elmundo.cr": ("El Mundo CR", "cr"),
    "diarioextra.com": ("Diario Extra", "cr"),
    "extra.cr": ("Diario Extra", "cr"),
    "ncrnoticias.com": ("NCR Noticias", "cr"),
    "columbia.co.cr": ("Noticias Columbia", "cr"),
    "sinart.go.cr": ("SINART", "cr"),
    "ticotimes.net": ("The Tico Times", "cr"),
    "costaricanews.com": ("The Costa Rica News", "cr"),
    "crprensa.com": ("CRPrensa", "cr"),
    "amprensa.com": ("AMPrensa", "cr"),
    "lateja.cr": ("La Teja", "cr"),
    "hoyeneltec.tec.ac.cr": ("Hoy en el TEC", "cr"),
    "forbescentroamerica.com": ("Forbes Centroamérica", "cr"),
    "estrategiaynegocios.net": ("Estrategia & Negocios", "cr"),
    "elcapitalfinanciero.com": ("El Capital Financiero", "cr"),
    # Prensa general, economía y ciencia (internacional)
    "nytimes.com": ("The New York Times", "intl"),
    "washingtonpost.com": ("The Washington Post", "intl"),
    "wsj.com": ("The Wall Street Journal", "intl"),
    "ft.com": ("Financial Times", "intl"),
    "bloomberg.com": ("Bloomberg", "intl"),
    "bloomberglinea.com": ("Bloomberg Línea", "intl"),
    "reuters.com": ("Reuters", "intl"),
    "apnews.com": ("Associated Press", "intl"),
    "bbc.com": ("BBC", "intl"),
    "bbc.co.uk": ("BBC", "intl"),
    "theguardian.com": ("The Guardian", "intl"),
    "economist.com": ("The Economist", "intl"),
    "cnbc.com": ("CNBC", "intl"),
    "cnn.com": ("CNN", "intl"),
    "forbes.com": ("Forbes", "intl"),
    "businessinsider.com": ("Business Insider", "intl"),
    "axios.com": ("Axios", "intl"),
    "semafor.com": ("Semafor", "intl"),
    "time.com": ("TIME", "intl"),
    "theatlantic.com": ("The Atlantic", "intl"),
    "newyorker.com": ("The New Yorker", "intl"),
    "npr.org": ("NPR", "intl"),
    "politico.com": ("Politico", "intl"),
    "politico.eu": ("Politico Europe", "intl"),
    "elpais.com": ("El País", "intl"),
    "elmundo.es": ("El Mundo", "intl"),
    "infobae.com": ("Infobae", "intl"),
    "dw.com": ("DW", "intl"),
    "france24.com": ("France 24", "intl"),
    "euronews.com": ("Euronews", "intl"),
    "latimes.com": ("Los Angeles Times", "intl"),
    "fortune.com": ("Fortune", "intl"),
    "fastcompany.com": ("Fast Company", "intl"),
    "hbr.org": ("Harvard Business Review", "intl"),
    "nature.com": ("Nature", "intl"),
    "science.org": ("Science", "intl"),
    "quantamagazine.org": ("Quanta Magazine", "intl"),
    # Medios de tecnología, ciberseguridad e IA
    "techcrunch.com": ("TechCrunch", "intl"),
    "theverge.com": ("The Verge", "intl"),
    "wired.com": ("WIRED", "intl"),
    "arstechnica.com": ("Ars Technica", "intl"),
    "technologyreview.com": ("MIT Technology Review", "intl"),
    "technologyreview.es": ("MIT Technology Review", "intl"),
    "theinformation.com": ("The Information", "intl"),
    "venturebeat.com": ("VentureBeat", "intl"),
    "the-decoder.com": ("THE DECODER", "intl"),
    "thedecoder.com": ("THE DECODER", "intl"),
    "404media.co": ("404 Media", "intl"),
    "restofworld.org": ("Rest of World", "intl"),
    "zdnet.com": ("ZDNET", "intl"),
    "cnet.com": ("CNET", "intl"),
    "engadget.com": ("Engadget", "intl"),
    "mashable.com": ("Mashable", "intl"),
    "gizmodo.com": ("Gizmodo", "intl"),
    "xataka.com": ("Xataka", "intl"),
    "genbeta.com": ("Genbeta", "intl"),
    "hipertextual.com": ("Hipertextual", "intl"),
    "siliconangle.com": ("SiliconANGLE", "intl"),
    "theregister.com": ("The Register", "intl"),
    "spectrum.ieee.org": ("IEEE Spectrum", "intl"),
    "platformer.news": ("Platformer", "intl"),
    "stratechery.com": ("Stratechery", "intl"),
    "semianalysis.com": ("SemiAnalysis", "intl"),
    "tldr.tech": ("TLDR", "intl"),
    "bensbites.co": ("Ben's Bites", "intl"),
    "bensbites.com": ("Ben's Bites", "intl"),
    "therundown.ai": ("The Rundown AI", "intl"),
    "ainews.smol.ai": ("AI News", "intl"),
    "decrypt.co": ("Decrypt", "intl"),
    "sifted.eu": ("Sifted", "intl"),
    "techradar.com": ("TechRadar", "intl"),
    "tomshardware.com": ("Tom's Hardware", "intl"),
    "9to5mac.com": ("9to5Mac", "intl"),
    "9to5google.com": ("9to5Google", "intl"),
    "macrumors.com": ("MacRumors", "intl"),
    "androidauthority.com": ("Android Authority", "intl"),
    "bleepingcomputer.com": ("BleepingComputer", "intl"),
    "krebsonsecurity.com": ("Krebs on Security", "intl"),
    "darkreading.com": ("Dark Reading", "intl"),
    "thehackernews.com": ("The Hacker News", "intl"),
    "infoq.com": ("InfoQ", "intl"),
    "contxto.com": ("Contxto", "intl"),
    "latamlist.com": ("LatamList", "intl"),
}

_MEDIA_DOMAINS_BY_LEN = sorted(MEDIA_OUTLETS, key=len, reverse=True)
_MEDIA_PREFIXES = ("www.", "m.", "mobile.", "amp.")


def media_outlet(domain: str) -> dict | None:
    """Identifica si un dominio pertenece a un medio del catálogo fijo; None si no coincide."""
    d = (domain or "").strip().lower()
    for p in _MEDIA_PREFIXES:
        d = d.removeprefix(p)
    if not d:
        return None
    if d in MEDIA_OUTLETS:
        name, scope = MEDIA_OUTLETS[d]
        return {"domain": d, "name": name, "scope": scope}
    for key in _MEDIA_DOMAINS_BY_LEN:
        if d.endswith("." + key):
            name, scope = MEDIA_OUTLETS[key]
            return {"domain": key, "name": name, "scope": scope}
    return None


def links(con, chat_id: int, d_from: str | None = None, d_to: str | None = None) -> list[dict]:
    where, p = _where(chat_id, d_from, d_to)
    rows = con.execute(
        f"""SELECT l.url, l.domain, m.id, m.ts_local, COALESCE(ca.display_label, a.display_label, m.author_raw) author
            FROM links l JOIN messages m ON m.id = l.message_id
            LEFT JOIN authors a ON a.id = m.author_id LEFT JOIN authors ca ON ca.id = a.canonical_id
            WHERE {where} ORDER BY m.seq""", p).fetchall()
    groups: dict[str, dict] = {}
    for r in rows:
        key = link_key(r["url"])
        outlet = media_outlet(r["domain"])
        g = groups.setdefault(key, {
            "kind": "link", "key": key, "url": clean_url(r["url"]), "domain": r["domain"],
            "outlet": outlet["name"] if outlet else None,
            "outlet_scope": outlet["scope"] if outlet else None,
            "messages": set(), "first_shared": r["ts_local"], "sharers": set(),
        })
        g["messages"].add(r["id"])
        g["last_shared"], g["message_id"], g["author"] = r["ts_local"], r["id"], r["author"]
        if r["author"]:
            g["sharers"].add(r["author"])
    return [{**{k: v for k, v in g.items() if k != "messages"}, "shares": len(g["messages"]), "sharers": sorted(g["sharers"])}
            for g in groups.values()]


def media_summary(con, chat_id: int, d_from: str | None = None, d_to: str | None = None, *,
                  limit_outlets: int = 20, limit_links: int = 12) -> dict:
    """Resumen determinista de medios de comunicación citados y sus enlaces en el período."""
    where, p = _where(chat_id, d_from, d_to)
    rows = con.execute(
        f"""SELECT l.url, l.domain, m.id, m.ts_local, COALESCE(ca.display_label, a.display_label, m.author_raw) author
            FROM links l JOIN messages m ON m.id = l.message_id
            LEFT JOIN authors a ON a.id = m.author_id LEFT JOIN authors ca ON ca.id = a.canonical_id
            WHERE {where} ORDER BY m.seq""", p).fetchall()
    total_links = 0
    all_msgs: set[int] = set()
    by_outlet: dict[tuple[str, str], dict] = {}
    by_link: dict[str, dict] = {}
    for r in rows:
        outlet = media_outlet(r["domain"])
        if not outlet:
            continue
        total_links += 1
        all_msgs.add(r["id"])
        lk_key = link_key(r["url"])
        okey = (outlet["name"], outlet["scope"])
        o = by_outlet.setdefault(okey, {
            "domain": outlet["domain"], "name": outlet["name"], "scope": outlet["scope"],
            "links": 0, "msgs": set(), "keys": set(), "domain_counts": {},
        })
        o["links"] += 1
        o["msgs"].add(r["id"])
        o["keys"].add(lk_key)
        o["domain_counts"][outlet["domain"]] = o["domain_counts"].get(outlet["domain"], 0) + 1

        g = by_link.setdefault(lk_key, {
            "kind": "link", "key": lk_key, "url": clean_url(r["url"]), "domain": outlet["domain"],
            "outlet": outlet["name"], "outlet_scope": outlet["scope"],
            "messages": set(), "first_shared": r["ts_local"], "sharers": set(),
        })
        g["messages"].add(r["id"])
        g["last_shared"], g["message_id"], g["author"] = r["ts_local"], r["id"], r["author"]
        if r["author"]:
            g["sharers"].add(r["author"])

    ranked_outlets = sorted(by_outlet.values(), key=lambda x: (-x["links"], -len(x["msgs"]), x["name"]))
    outlets = [{
        "domain": max(o["domain_counts"], key=lambda d: (o["domain_counts"][d], d)),
        "name": o["name"],
        "scope": o["scope"],
        "messages": len(o["msgs"]),
        "links": o["links"],
        "distinct_links": len(o["keys"]),
    } for o in ranked_outlets[:limit_outlets]]

    media_links = [{**{k: v for k, v in g.items() if k != "messages"}, "shares": len(g["messages"]),
                    "sharers": sorted(g["sharers"])} for g in by_link.values()]
    media_links.sort(key=lambda it: (it["shares"], it["last_shared"]), reverse=True)

    return {
        "total_links": total_links,
        "distinct_links": len(by_link),
        "messages": len(all_msgs),
        "distinct_outlets": len(by_outlet),
        "outlets": outlets,
        "links": media_links[:limit_links] if limit_links > 0 else [],
        "note": MEDIA_CATALOG_NOTE,
    }


def library(con, chat_id: int, *, kind: str = "document", q: str | None = None, order: str = "recent",
            d_from: str | None = None, d_to: str | None = None, limit: int = 50, offset: int = 0) -> dict:
    docs, unnamed = documents(con, chat_id, d_from, d_to)
    lks = links(con, chat_id, d_from, d_to)
    media_lks = [lk for lk in lks if lk["outlet"] is not None]
    media_info = media_summary(con, chat_id, d_from, d_to, limit_outlets=20, limit_links=0)
    if kind == "document":
        items = docs
    elif kind == "media":
        items = media_lks
    else:
        items = lks
    needle = (q or "").casefold().strip()
    if needle:
        words = needle.split()

        def hay(it: dict) -> str:
            if it["kind"] == "document":
                return " ".join([it["title"], it["key"]] + [v["name"] for v in it["versions"]] + it["sharers"]).casefold()
            return " ".join([it["url"], it["domain"], it.get("outlet") or ""] + it["sharers"]).casefold()
        items = [it for it in items if all(w in hay(it) for w in words)]
    if order == "shared":
        items.sort(key=lambda it: (it["shares"], it["last_shared"]), reverse=True)
    else:
        items.sort(key=lambda it: it["last_shared"], reverse=True)
    limit, offset = max(1, min(int(limit), 200)), max(0, int(offset))
    doc_note = (
        "Los archivos no están en la exportación: aquí consta que se compartieron, cuándo y por quién. La «última "
        "versión» es el número de versión más alto que aparece en el nombre del archivo dentro de este chat; no "
        "se puede saber si existe una más nueva compartida en otro lugar, como enlace o con otro nombre."
    )
    return {
        "kind": kind, "total": len(items), "limit": limit, "offset": offset, "items": items[offset: offset + limit],
        "outlets": media_info["outlets"],
        "counts": {
            "documents": len(docs), "document_shares": sum(d["shares"] for d in docs), "unnamed_documents": unnamed,
            "links": len(lks), "link_shares": sum(l["shares"] for l in lks),
            "media_links": len(media_lks), "media_link_shares": sum(l["shares"] for l in media_lks),
            "media_outlets": media_info["distinct_outlets"],
        },
        "note": MEDIA_CATALOG_NOTE if kind == "media" else doc_note,
    }
