"""Wrapped: conteos deterministas, privacidad por defecto, stickers embebidos, HTTP y CLI."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import zipfile

import pytest
from conftest import api_client, do_import

from community_lens import cli, importer, stats, wrapped


def _webp(tag: bytes) -> bytes:
    body = b"WEBPVP8L" + tag
    return b"RIFF" + len(body).to_bytes(4, "little") + body


STK_A = _webp(b"cafe-tico")
STK_B = _webp(b"cohete-ia")

SYNTHETIC_LINES = [
    ("[1/10/26, 09:00:00] Ana Pura: Bienvenidos al año de IA en Costa Rica https://github.com/fair-cr/recursos?utm_source=wa", None),
    ("[1/10/26, 09:05:00] Beto Dev: Qué buena vibra! https://arxiv.org/abs/2601.00001", None),
    ("[1/10/26, 09:06:00] Ana Pura: ‎<attached: 00000003-STICKER-2026-01-10-09-06-00.webp>", ("00000003-STICKER-2026-01-10-09-06-00.webp", STK_A)),
    ("[1/11/26, 14:20:00] Carla ML: Les comparto este repo https://github.com/fair-cr/recursos?utm_campaign=enero", None),
    ("[1/11/26, 14:25:00] Beto Dev: ‎<attached: 00000005-STICKER-2026-01-11-14-25-00.webp>", ("00000005-STICKER-2026-01-11-14-25-00.webp", STK_A)),
    ("[1/12/26, 02:15:00] Beto Dev: Probando modelos locales a las dos de la mañana", None),
    ("[1/12/26, 02:16:00] Beto Dev: Funcionó rapidísimo en la laptop", None),
    ("[1/12/26, 02:17:00] Beto Dev: Mañana paso el benchmark completo", None),
    ("[1/12/26, 02:18:00] Beto Dev: También probé otro cuantizado", None),
    ("[1/12/26, 02:19:00] Beto Dev: Listo, ahora sí a dormir", None),
    ("[2/05/26, 20:10:00] Ana Pura: Guía de estudio v1.pdf ‎documento omitido", None),
    ("[2/05/26, 20:11:00] Carla ML: ‎<attached: 00000012-STICKER-2026-02-05-20-11-00.webp>", ("00000012-STICKER-2026-02-05-20-11-00.webp", STK_B)),
    ("[2/05/26, 20:12:00] Ana Pura: https://youtube.com/watch?v=demo123&si=tracking99", None),
    ("[2/05/26, 20:13:00] Ana Pura: ‎sticker omitido", None),
]


def _make_zip() -> bytes:
    buf = io.BytesIO()
    txt = "\n".join(line for line, _ in SYNTHETIC_LINES).encode("utf-8")
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("_chat.txt", txt)
        for _, f in SYNTHETIC_LINES:
            if f:
                z.writestr(f[0], f[1])
    return buf.getvalue()


def _import_synthetic(con) -> int:
    raw = _make_zip()
    txt, name = importer.unzip_chat(raw, "WhatsApp Chat - FAIR Demo.zip")
    pv = importer.preview(con, txt, name, "America/Costa_Rica", "MDY", stickers=importer.zip_stickers(raw))
    res = importer.commit(con, pv["token"], name, chat_id=None, chat_name="FAIR Demo",
                          tz_name="America/Costa_Rica", date_order="MDY")
    return res["chat_id"]


def test_wrapped_metrics_privacy_and_stickers(con):
    cid = _import_synthetic(con)

    # Por defecto: sin identificadores de autor, con stickers embebidos.
    anon = wrapped.build(con, cid, title="FAIR.CR Wrapped 2026")
    assert anon["title"] == "FAIR.CR Wrapped 2026"
    assert anon["longest_streak"] == {"days": 3, "start": "2026-01-10", "end": "2026-01-12"}
    assert anon["peak_day"]["day"] == "2026-01-12" and anon["peak_day"]["messages"] == 5
    assert anon["peak_month"]["month"] == "2026-01" and anon["peak_month"]["messages"] == 10
    assert anon["top_domains"][0]["domain"] == "github.com" and anon["top_domains"][0]["links"] == 2
    assert anon["top_links"][0]["url"] == "https://github.com/fair-cr/recursos" and anon["top_links"][0]["shares"] == 2
    assert anon["stickers"]["sticker_messages"] == 4 and anon["stickers"]["with_image"] == 3
    assert anon["stickers"]["items"][0]["times"] == 2
    expected_b64 = base64.b64encode(STK_A).decode("ascii")
    assert anon["stickers"]["items"][0]["data_uri"] == f"data:image/webp;base64,{expected_b64}"
    assert anon["authors"] is None and anon["awards"] == [] and anon["stickers"]["items"][0]["senders"] == []

    html_anon = wrapped.to_html(anon)
    assert "<script" not in html_anon.lower()
    assert f"data:image/webp;base64,{expected_b64}" in html_anon
    # Ningún nombre de participante aparece en el modo por defecto.
    for name in ("Ana Pura", "Beto Dev", "Carla ML"):
        assert name not in html_anon

    # Sin imágenes de stickers: archivo más liviano y aviso claro.
    no_img = wrapped.build(con, cid, include_stickers=False)
    assert all(it["data_uri"] is None for it in no_img["stickers"]["items"])
    assert "data:image/webp" not in wrapped.to_html(no_img)

    # Con autores: podio, menciones y reconciliación de alias.
    named = wrapped.build(con, cid, include_authors=True)
    assert named["authors"][0]["label"] == "Beto Dev" and named["authors"][0]["messages"] == 7
    kickers = {a["kicker"]: a["label"] for a in named["awards"]}
    assert kickers["Más mensajes enviados"] == "Beto Dev"
    assert kickers["Más noctámbulo"] == "Beto Dev"
    assert kickers["Mayor fuente de enlaces"] == "Ana Pura"
    html_named = wrapped.to_html(named)
    assert "Beto Dev" in html_named and "Ana Pura" in html_named and "Carla ML" in html_named

    # Al unir alias (Carla ML → Ana Pura), el podio refleja el conteo unido.
    au = {r["display_label"]: r["id"] for r in con.execute("SELECT id, display_label FROM authors WHERE chat_id=?", (cid,))}
    stats.merge_author(con, au["Carla ML"], au["Ana Pura"])
    merged = wrapped.build(con, cid, include_authors=True)
    assert merged["authors"][0]["label"] in ("Ana Pura", "Beto Dev")
    by_lbl = {a["label"]: a["messages"] for a in merged["authors"]}
    assert by_lbl["Ana Pura"] == 7 and "Carla ML" not in by_lbl


def test_wrapped_escapes_html_and_handles_empty_period(con):
    cid = do_import(con, "ios_mdy_24h.txt")["chat_id"]
    empty = wrapped.build(con, cid, d_from="2030-01-01", d_to="2030-12-31", title='<script>alert("x")</script>')
    html = wrapped.to_html(empty)
    assert "<script" not in html.lower()
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in html
    assert "Sin enlaces registrados" in html


@pytest.fixture
def client():
    with api_client() as c:
        yield c


def test_wrapped_http_endpoint_and_csp(client):
    pv = client.post("/api/imports/preview", params={"filename": "FAIR.zip", "date_order": "MDY"}, content=_make_zip()).json()
    cid = client.post("/api/imports/commit", json={
        "token": pv["token"], "file_name": "FAIR.zip", "chat_name": "FAIR.CR",
        "timezone": "America/Costa_Rica", "date_order": "MDY",
    }).json()["chat_id"]

    r = client.get("/api/wrapped", params={"chat_id": cid, "title": "FAIR.CR Wrapped 2026", "download": "true"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "attachment" in r.headers["content-disposition"] and "wrapped_FAIR" in r.headers["content-disposition"]
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "img-src data:" in csp and "script-src" not in csp
    assert "FAIR.CR Wrapped 2026" in r.text and "Beto Dev" not in r.text

    r_named = client.get("/api/wrapped", params={"chat_id": cid, "include_authors": "true"})
    assert r_named.status_code == 200 and "Beto Dev" in r_named.text

    assert client.get("/api/wrapped", params={"chat_id": cid, "from": "ayer"}).status_code == 422
    assert client.get("/api/wrapped", params={"chat_id": 999999}).status_code == 404


def test_wrapped_cli_generates_html_from_zip(tmp_path):
    zip_path = tmp_path / "fair.zip"
    out_path = tmp_path / "out" / "fair-wrapped.html"
    zip_path.write_bytes(_make_zip())

    code = cli.wrapped_cli([
        "--archivo", str(zip_path), "--grupo", "FAIR.CR", "--orden-fecha", "MDY",
        "--titulo", "FAIR.CR Wrapped 2026", "--con-autores", "--salida", str(out_path),
    ])
    assert code == cli.EXIT_OK
    html = out_path.read_text(encoding="utf-8")
    assert "FAIR.CR Wrapped 2026" in html and "Beto Dev" in html and "data:image/webp;base64," in html


def test_web_bundle_sanitizes_phones_private_links_and_merges_domains(con, tmp_path):
    lines = [
        "[1/10/26, 10:00:00] ~ Ana Pura: https://youtu.be/abc123",
        "[1/10/26, 10:01:00] ~ Ana Pura: https://www.youtube.com/watch?v=xyz999",
        "[1/10/26, 10:02:00] +506 8888 9999: https://chat.whatsapp.com/SecretInvite123",
        "[1/10/26, 10:03:00] +506 8888 9999: https://chat.whatsapp.com/SecretInvite123",
        "[1/10/26, 10:04:00] +506 8888 9999: mensaje privado desde número",
        "[1/10/26, 10:05:00] +506 8888 9999: otro mensaje",
        "[1/10/26, 10:06:00] +506 8888 9999: uno más",
    ]
    res = do_import(con, "priv.txt", data="\n".join(lines).encode("utf-8"), date_order="MDY")
    cid = res["chat_id"]
    out_dir = tmp_path / "web"
    payload = wrapped.export_web_bundle(
        con, [{"chat_id": cid, "label": "Comunidad General"}], out_dir,
        title="FAIR.CR Wrapped 2026", include_authors=True, include_stickers=False,
        cta_whatsapp="https://fair.cr/whatsapp", cta_site="https://fair.cr",
    )
    ch = payload["channels"][0]
    # youtu.be y youtube.com quedan unificados bajo youtube.com.
    doms = {d["domain"]: d["links"] for d in ch["top_domains"]}
    assert doms["youtube.com"] == 2
    # chat.whatsapp.com no aparece en los enlaces públicos repetidos.
    assert all("chat.whatsapp.com" not in lk["url"] for lk in ch["top_links"])
    # El número de teléfono nunca sale en autores ni premios; se limpia el prefijo '~ '.
    raw_json = (out_dir / "data" / "wrapped.json").read_text(encoding="utf-8")
    assert "8888" not in raw_json and "SecretInvite123" not in raw_json
    assert [a["label"] for a in ch["authors"]] == ["Ana Pura"]

    ctx_path = tmp_path / "ctx.txt"
    info = wrapped.export_pseudonymized_context(con, cid, ctx_path)
    ctx = ctx_path.read_text(encoding="utf-8")
    assert info["messages"] == 7 and "P01:" in ctx and "8888" not in ctx and "Ana Pura" not in ctx
    assert "SecretInvite123" not in ctx and "[enlace privado]" in ctx
    with pytest.raises(ValueError):
        wrapped.export_pseudonymized_context(con, cid, tmp_path / "public" / "leak.txt")


def test_group_stickers_by_author_collapses_pack(con, tmp_path):
    stk1, stk2, stk3 = _webp(b"cat-1"), _webp(b"cat-2"), _webp(b"meme-3")
    lines = [
        ("[1/10/26, 09:00:00] PackBot: ‎<attached: 00000001-STICKER-2026-01-10-09-00-00.webp>", ("00000001-STICKER-2026-01-10-09-00-00.webp", stk1)),
        ("[1/10/26, 09:01:00] PackBot: ‎<attached: 00000002-STICKER-2026-01-10-09-01-00.webp>", ("00000002-STICKER-2026-01-10-09-01-00.webp", stk1)),
        ("[1/10/26, 09:02:00] PackBot: ‎<attached: 00000003-STICKER-2026-01-10-09-02-00.webp>", ("00000003-STICKER-2026-01-10-09-02-00.webp", stk2)),
        ("[1/10/26, 09:03:00] Ana Pura: ‎<attached: 00000004-STICKER-2026-01-10-09-03-00.webp>", ("00000004-STICKER-2026-01-10-09-03-00.webp", stk3)),
    ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("_chat.txt", "\n".join(line for line, _ in lines).encode("utf-8"))
        for _, f in lines:
            z.writestr(f[0], f[1])
    raw = buf.getvalue()
    txt, name = importer.unzip_chat(raw, "Pack.zip")
    pv = importer.preview(con, txt, name, "America/Costa_Rica", "MDY", stickers=importer.zip_stickers(raw))
    cid = importer.commit(con, pv["token"], name, chat_id=None, chat_name="Pack", tz_name="America/Costa_Rica", date_order="MDY")["chat_id"]

    payload = wrapped.export_web_bundle(
        con, [{"chat_id": cid, "label": "General"}], tmp_path / "pub",
        title="Demo", include_authors=True, group_stickers_by_author={"PackBot"},
    )
    items = payload["channels"][0]["stickers"]["items"]
    assert len(items) == 2
    assert items[0]["times"] == 3 and len(items[0]["pack"]) == 2
    assert items[1]["times"] == 1 and "pack" not in items[1]


def test_wrapped_media_section_separates_press_from_social(con, tmp_path):
    lines = [
        "[1/10/26, 09:00:00] Ana Pura: https://x.com/demo/status/1",
        "[1/10/26, 09:01:00] Ana Pura: https://youtu.be/demo1",
        "[1/10/26, 09:02:00] Ana Pura: https://www.nacion.com/tecnologia/nota-ia/?utm_source=wa",
        "[1/10/26, 09:03:00] Beto Dev: https://nacion.com/tecnologia/nota-ia/",
        "[1/10/26, 09:04:00] Beto Dev: https://techcrunch.com/2026/01/10/ai-boom/",
        "[1/10/26, 09:05:00] Carla ML: https://delfino.cr/2026/01/comunidad-ia",
    ]
    cid = do_import(con, "medios_w.txt", data="\n".join(lines).encode("utf-8"), date_order="MDY")["chat_id"]
    data = wrapped.build(con, cid, title="FAIR Wrapped")
    media = data["media"]
    assert media["total_links"] == 4 and media["distinct_outlets"] == 3
    names = [o["name"] for o in media["outlets"]]
    assert names[0] == "La Nación" and set(names) == {"La Nación", "TechCrunch", "Delfino.cr"}
    assert all(lk["domain"] not in ("x.com", "youtube.com") for lk in media["links"])

    html = wrapped.to_html(data)
    assert 'id="medios"' in html and "Qué medios leyó la comunidad" in html
    assert "La Nación" in html and "TechCrunch" in html and "Delfino.cr" in html
    assert "Ana Pura" not in html and "Beto Dev" not in html

    bundle = wrapped.export_web_bundle(
        con, [{"chat_id": cid, "label": "General"}], tmp_path / "web",
        title="FAIR Wrapped", include_authors=False, include_stickers=False,
    )
    assert bundle["channels"][0]["media"]["distinct_outlets"] == 3
    assert bundle["channels"][0]["media_outlets"]["cr_links"] == 3
    assert bundle["channels"][0]["media_outlets"]["intl_links"] == 1
    assert bundle["community"] == "" and bundle["cta"]["body"] == ""


def test_spam_and_excluded_stickers(con, tmp_path):
    stk1, stk2, stk3 = _webp(b"spam-1"), _webp(b"spam-2"), _webp(b"good-3")
    lines = [
        ("[1/10/26, 09:00:00] SpamBot: ‎<attached: 00000001-STICKER-2026-01-10-09-00-00.webp>", ("00000001-STICKER-2026-01-10-09-00-00.webp", stk1)),
        ("[1/10/26, 09:01:00] SpamBot: ‎<attached: 00000002-STICKER-2026-01-10-09-01-00.webp>", ("00000002-STICKER-2026-01-10-09-01-00.webp", stk1)),
        ("[1/10/26, 09:02:00] SpamBot: ‎<attached: 00000003-STICKER-2026-01-10-09-02-00.webp>", ("00000003-STICKER-2026-01-10-09-02-00.webp", stk2)),
        ("[1/10/26, 09:03:00] Ana Pura: ‎<attached: 00000004-STICKER-2026-01-10-09-03-00.webp>", ("00000004-STICKER-2026-01-10-09-03-00.webp", stk3)),
    ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("_chat.txt", "\n".join(line for line, _ in lines).encode("utf-8"))
        for _, f in lines:
            z.writestr(f[0], f[1])
    raw = buf.getvalue()
    txt, name = importer.unzip_chat(raw, "Spam.zip")
    pv = importer.preview(con, txt, name, "America/Costa_Rica", "MDY", stickers=importer.zip_stickers(raw))
    cid = importer.commit(con, pv["token"], name, chat_id=None, chat_name="Spam", tz_name="America/Costa_Rica", date_order="MDY")["chat_id"]

    # spam_sticker_authors resta del conteo, excluye del podio/remitentes y mueve a filtered_spam.
    res = wrapped.build(con, cid, include_authors=True, spam_sticker_authors={"SpamBot"})
    st = res["stickers"]
    assert st["sticker_messages"] == 1 and st["with_image"] == 1 and st["distinct"] == 1
    assert len(st["items"]) == 1 and st["items"][0]["times"] == 1
    assert [s["label"] for s in st["senders"]] == ["Ana Pura"]
    assert st["filtered_spam"]["total_times"] == 3 and st["filtered_spam"]["count"] == 2

    # exclude_stickers omite por prefijo sha256.
    good_pref = hashlib.sha256(stk3).hexdigest()[:10]
    res_ex = wrapped.build(con, cid, exclude_stickers={good_pref}, spam_sticker_authors={"SpamBot"})
    assert res_ex["stickers"]["items"] == []


def test_wrapped_cli_web_dir_multi_group_and_context(con, tmp_path):
    cid1 = do_import(con, "g1.txt", data=b"[1/10/26, 09:00:00] Ana: Hola grupo 1\n", date_order="MDY")["chat_id"]
    cid2 = do_import(con, "g2.txt", data=b"[1/11/26, 10:00:00] Beto: Hola grupo 2\n", date_order="MDY")["chat_id"]

    web_dir = tmp_path / "web"
    code = cli.wrapped_cli([
        "--grupo-id", str(cid1), "--grupo-id", str(cid2),
        "--canal-nombre", "General", "--canal-nombre", "Proyectos",
        "--comunidad", "DemoCom", "--subtitulo", "Subtítulo demo",
        "--cta-texto", "Sumate a DemoCom", "--cta-sitio", "https://example.org",
        "--sin-stickers", "--web-dir", str(web_dir),
    ])
    assert code == cli.EXIT_OK
    payload = json.loads((web_dir / "data" / "wrapped.json").read_text(encoding="utf-8"))
    assert payload["community"] == "DemoCom" and payload["title"] == "DemoCom Wrapped"
    assert payload["subtitle"] == "Subtítulo demo"
    assert payload["cta"]["body"] == "Sumate a DemoCom" and payload["cta"]["site_url"] == "https://example.org"
    assert [ch["label"] for ch in payload["channels"]] == ["General", "Proyectos"]

    # Varios --grupo-id con --salida falla explícitamente en lugar de ignorar el segundo grupo.
    bad = cli.wrapped_cli(["--grupo-id", str(cid1), "--grupo-id", str(cid2), "--salida", str(tmp_path / "x.html")])
    assert bad == cli.EXIT_ERROR

    # --exportar-contexto escribe historial seudonimizado para un grupo.
    ctx_path = tmp_path / "ctx.txt"
    code_ctx = cli.wrapped_cli(["--grupo-id", str(cid1), "--exportar-contexto", str(ctx_path)])
    assert code_ctx == cli.EXIT_OK
    ctx_text = ctx_path.read_text(encoding="utf-8")
    assert "P01:" in ctx_text and "Ana" not in ctx_text
