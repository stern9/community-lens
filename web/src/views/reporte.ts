// Reporte y Wrapped: resúmenes agregados del grupo y período, para compartir fuera de la app.
import * as api from "../api.js";
import { h, kind, put } from "../dom.js";
import { emptyState, toast, view, type View } from "../shell.js";
import { scope, state } from "../state.js";

export const viewReporte: View = async () => {
  if (state.chatId == null) return emptyState();
  const activeChat = state.chats.find((c) => c.id === state.chatId);

  const wrappedTitle = h("input", { type: "text", maxlength: 120, placeholder: activeChat?.name ?? "Ej. Wrapped de la comunidad 2026" });
  const wrappedAuthors = h("input", { type: "checkbox" });
  const wrappedStickers = h("input", { type: "checkbox", checked: true });
  const wrappedOpts = (download = false) => ({
    includeAuthors: wrappedAuthors.checked,
    includeStickers: wrappedStickers.checked,
    title: wrappedTitle.value,
    download,
  });

  const inc = h("input", { type: "checkbox" });
  const pre = h("pre", { class: "report" });
  const refresh = async (): Promise<void> => { pre.textContent = await api.getReportText(scope(), inc.checked); };
  const copy = async (): Promise<void> => {
    try { await navigator.clipboard.writeText(pre.textContent ?? ""); toast("Texto copiado."); }
    catch { toast("No se pudo copiar; seleccioná el texto."); }
  };
  inc.addEventListener("change", () => void refresh());

  put(view,
    h("section", { class: "card" },
      h("h2", null, "Wrapped de la comunidad", kind("fact", "hecho")),
      h("p", null, h("small", null,
        "Página visual autocontenida (sin JavaScript ni recursos externos) con el pulso mensual, horario pico, fuentes más compartidas, salón de la fama de stickers y formato del chat para el grupo y período elegidos arriba. Incluye vista en tarjetas (ideal para capturas) y vista póster.")),
      h("label", { class: "field" }, "Título de portada (opcional; si queda vacío usa el nombre del grupo)", wrappedTitle),
      h("label", { class: "row" }, wrappedAuthors, "Incluir nombres o identificadores de participantes (podio y menciones: datos personales)"),
      h("label", { class: "row" }, wrappedStickers, "Incluir imágenes de stickers en el archivo HTML (requiere exportación .zip con archivos)"),
      h("div", { class: "actions" },
        h("button", { onclick: () => { window.open(api.wrappedUrl(scope(), wrappedOpts(false)), "_blank", "noopener"); } }, "Abrir Wrapped"),
        h("button", { class: "ghost", onclick: () => { location.href = api.wrappedUrl(scope(), wrappedOpts(true)); } }, "Descargar HTML"))),
    h("section", { class: "card" },
      h("h2", null, "Reporte agregado para compartir"),
      h("p", null, h("small", null, "Contiene solo datos agregados del grupo y período elegidos arriba. No incluye mensajes ni citas, y no se publica en ningún lado: vos decidís a quién enviarlo.")),
      h("label", { class: "row" }, inc, "Incluir los 10 identificadores con más mensajes (nombres o teléfonos: datos personales)"),
      h("div", { class: "actions" },
        h("button", { onclick: () => { window.open(api.reportUrl(scope(), "html", inc.checked), "_blank", "noopener"); } }, "Abrir HTML"),
        h("button", { class: "ghost", onclick: () => { location.href = api.reportUrl(scope(), "html", inc.checked, true); } }, "Descargar HTML"),
        h("button", { class: "ghost", onclick: () => { location.href = api.reportUrl(scope(), "txt", inc.checked, true); } }, "Descargar TXT"),
        h("button", { class: "ghost", onclick: () => void copy() }, "Copiar texto")),
      pre));
  await refresh();
};
