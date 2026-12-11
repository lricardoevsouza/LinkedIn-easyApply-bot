"""Preenche as perguntas do Easy Apply de forma DETERMINÍSTICA.

Fluxo, para cada pergunta vazia da etapa atual do formulário:
    1. lê o texto da pergunta (+ opções, se houver) direto do DOM  -> nenhum LLM lê a página aqui
    2. envia SÓ esse texto ao Ollama e ESPERA a resposta
    3. escreve/seleciona a resposta no campo (Playwright)
    4. passa para a próxima pergunta

O conteúdo da página nunca vai para o llama-job-bot: só o texto de cada pergunta.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections import Counter
from dataclasses import dataclass, field

from ollama_qa import MULTI_SEP, UNKNOWN, OllamaAnswerer

log = logging.getLogger("bot.form")

SKIP_QUESTION = re.compile(r"resume|curr[ií]culo|\bcv\b|cover letter|carta de apresenta", re.I)
FOLLOW = re.compile(r"follow|seguir", re.I)
FILE_RX = re.compile(r"\.(pdf|docx?|rtf|txt)\b", re.I)
# Nome acessível do botão. ANCORADO no início: o card da vaga começa pelo título, então não casa.
EASY_APPLY_RX = re.compile(r"^\s*(easy apply|candidatura simplificada)", re.I)
_TITLE_SELECTORS = (".job-details-jobs-unified-top-card__job-title", ".jobs-unified-top-card__job-title", "h1")
_COMPANY_SELECTORS = (".job-details-jobs-unified-top-card__company-name", ".jobs-unified-top-card__company-name")
# Documentos pessoais: nunca insistir com o modelo (ele inventa um número falso).
PERSONAL_ID = re.compile(r"\b(cpf|cnpj|rg|cnh|pis|ctps|passaporte|passport|ssn|social security|national id|"
                         r"documento de identidade|identity (card|number)|tax id)\b", re.I)
# Erros de FORMATO, que valem uma nova tentativa com o Ollama.
FORMAT_ERROR = re.compile(r"number|decimal|numeric|n[uú]mero|num[eé]ric|integer|inteiro|larger than|"
                          r"maior que|less than|menor que|between|entre|format|formato|characters|caracteres", re.I)
NUMBER_HINT = re.compile(r"number|decimal|numeric|n[uú]mero|num[eé]rico", re.I)
YES = {"yes", "sim", "true"}

# Roda dentro da página. Etiqueta cada campo com data-bot-id para localizá-lo depois.
# Seletor ÚNICO de modal, usado aqui e em scripted.py. O Easy Apply atual é um <dialog open> nativo.
MODAL_SEL = ('dialog, [data-testid="dialog"], .jobs-easy-apply-modal, .artdeco-modal, [role="dialog"], '
             '[role="alertdialog"], [aria-modal="true"], [data-test-modal]')

# Roda dentro da página. Etiqueta cada campo com data-bot-id para localizá-lo depois.
EXTRACT_JS = r"""
() => {
  const visible = el => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const txt = el => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const dedupe = t => {                       // LinkedIn repete o rótulo ("Pergunta? Pergunta?")
    t = (t || '').trim();
    for (const sep of [' ', '']) {
      const n = (t.length - sep.length) / 2;
      if (Number.isInteger(n) && n > 0 && t.slice(0, n) === t.slice(n + sep.length)) return t.slice(0, n).trim();
    }
    return t;
  };
  const deepAll = (sel, root = document) => {          // atravessa shadow roots abertos
    const out = [...root.querySelectorAll(sel)];
    for (const el of root.querySelectorAll('*')) if (el.shadowRoot) out.push(...deepAll(sel, el.shadowRoot));
    return out;
  };
  const dialogs = deepAll('__MODAL__').filter(visible);
  const applyish = d => /easy-apply|apply|candidat|application/i.test(String(d.className) + ' ' + txt(d).slice(0, 300));
  const dlg = dialogs.find(d => d.querySelector('input, select, textarea')) || dialogs.find(applyish);
  if (!dlg) return null;                                // null = nenhum modal; [] = modal sem perguntas

  const labels = [...dlg.querySelectorAll('label')];
  const lines = el => (el.innerText || '').split('\n').map(s => s.trim()).filter(Boolean);
  const star = s => /\*\s*$/.test(s || '');
  const strip = s => (s || '').replace(/\s*\*+\s*$/, '').replace(/\s*\(required\)\s*$/i, '').trim();
  // Mensagens de erro/ajuda do LinkedIn não são a pergunta (ex.: "This field is required" em selects de data)
  const ERRMSG = /(this field is required|please (enter|select|make) a|invalid input|campo obrigat[oó]rio|este campo [eé] obrigat[oó]rio|entrada inv[aá]lida|selecione uma op[cç][aã]o)\.?/gi;
  const noErr = s => { const t = (s || '').replace(ERRMSG, ' ').replace(/\s+/g, ' ').trim(); return strip(t) ? t : ''; };
  // Checkbox único com rótulo genérico ("Yes", "I agree"): a pergunta de verdade está no bloco acima.
  const singleQ = (first, members) => {
    const own = noErr(labelOf(first)) || noErr(nearLabel(first));
    if (own && !/^(yes|sim|i agree|agree|concordo|ok|i accept|aceito|i confirm|confirmo)\.?$/i.test(strip(own))) return own;
    const ctx = noErr(legendText(first)) || noErr(prevText(members));
    return ctx ? (own ? ctx + ' [checkbox: ' + strip(own) + ']' : ctx) : own;
  };

  const labelOf = el => {
    const ids = el.getAttribute('aria-labelledby');
    if (ids) {
      const rt = el.getRootNode();
      const t = ids.split(/\s+/).map(i => txt((rt.getElementById ? rt : document).getElementById(i))).join(' ').trim();
      if (t) return dedupe(t);
    }
    if (el.id) {
      const l = labels.find(l => l.htmlFor === el.id);
      if (l && txt(l)) return dedupe(txt(l));
    }
    const al = el.getAttribute('aria-label');
    if (al && al.trim()) return dedupe(al);
    const wl = el.closest('label');
    if (wl && txt(wl)) return dedupe(txt(wl));
    return '';
  };
  // Rótulo escrito como <div> irmão do campo (sem <label>): sobe enquanto o contêiner tiver 1 só campo,
  // pulando contadores ("0/20"), asteriscos soltos, placeholders e as opções do próprio <select>.
  const junkLine = l => /^\d+\s*\/\s*\d+(\s*\S+)?$/.test(l) || /^\*+$/.test(l) || l.length < 2;
  const junk = l => junkLine(l) || /^(select|selecione|choose|escolha)\b/i.test(l);
  const nearLabel = el => {
    const own = el.tagName === 'SELECT' ? new Set([...el.options].map(o => txt(o))) : new Set();
    let p = el.parentElement;
    for (let i = 0; i < 6 && p && p !== dlg; i++, p = p.parentElement) {
      if (p.querySelectorAll('input, select, textarea').length !== 1) break;
      const first = lines(p).find(l => !junk(l) && !own.has(l));
      if (first) return dedupe(first);
    }
    return '';
  };
  const legendText = el => {
    const fs = el.closest('fieldset');
    if (!fs) return '';
    const lg = fs.querySelector('legend');
    if (lg && txt(lg)) return dedupe(txt(lg));
    const t = fs.querySelector('[data-test-form-builder-radio-button-form-component__title]');
    return t && txt(t) ? dedupe(txt(t)) : '';
  };
  // "Linha" de uma opção: maior ancestral (até 4 níveis, texto curto) que contém UM só campo. O texto da linha
  // é o rótulo que o usuário vê, qualquer que seja a marcação (label, <div> irmão, aria-labelledby...).
  const rowOf = m => {
    let best = m.parentElement, p = m.parentElement;
    for (let i = 0; i < 4 && p && p !== dlg; i++, p = p.parentElement) {
      if (p.querySelectorAll('input, select, textarea').length !== 1) break;
      if (txt(p).length > 160) break;
      best = p;
    }
    return best;
  };
  const optText = m => strip(dedupe(txt(rowOf(m)) || labelOf(m)));
  const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const isOptLine = optTexts => l => {                 // linha composta SÓ por rótulos de opções (mesmo na mesma linha)
    let rest = ' ' + l + ' ';
    for (const o of [...optTexts].sort((a, b) => b.length - a.length))
      if (o) rest = rest.replace(new RegExp('(?<![\\w])' + esc(o) + '(?![\\w])', 'gi'), ' ');
    return rest.replace(/[\s,;|\/*•·-]+/g, '').length === 0;
  };
  // Pergunta de um grupo de radios/checkboxes sem <fieldset>: as linhas ANTES da 1ª opção, no ancestral mais
  // próximo que contém todas as opções e nenhum outro campo. Pergunta de várias linhas vira uma só.
  const groupFallback = (members, optTexts) => {
    let p = members[0].parentElement;
    for (let i = 0; i < 8 && p && p !== dlg; i++, p = p.parentElement) {
      if (!members.every(m => p.contains(m))) continue;
      if (p.querySelectorAll('input, select, textarea').length > members.length) break;
      const ls = lines(p);
      const idx = ls.findIndex(isOptLine(optTexts));
      const pre = (idx === -1 ? ls : ls.slice(0, idx)).filter(l => !junkLine(l));
      if (pre.length) return dedupe(pre.join(' '));
    }
    return '';
  };
  // Plano B (estrutura plana, pergunta fora do bloco das opções): junta os blocos de texto consecutivos que vêm
  // logo antes do campo/1ª opção, parando no primeiro bloco que tenha outro campo dentro.
  const prevText = members => {
    let el = rowOf(members[0]);
    for (let up = 0; up < 5 && el && el !== dlg; up++, el = el.parentElement) {
      const blocks = [];
      for (let s = el.previousElementSibling; s; s = s.previousElementSibling) {
        if (s.querySelector('input, select, textarea')) break;
        const t = lines(s).filter(l => !junkLine(l));
        if (t.length) blocks.unshift(t.join(' '));
      }
      if (blocks.length) return dedupe(blocks.join(' '));
    }
    return '';
  };
  const container = el => el.closest('[data-test-form-element], .fb-dash-form-element, .jobs-easy-apply-form-section__grouping') || el.parentElement;
  const errorOf = el => {
    const c = container(el);
    const e = c && c.querySelector('.artdeco-inline-feedback--error, [data-test-form-element-error-messages], [role="alert"]');
    if (e && visible(e)) return dedupe(txt(e));
    // layout novo: o erro fica no texto de ajuda apontado por aria-describedby (ex.: "Invalid input" + contador "17/20")
    for (const hid of (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean)) {
      const h = document.getElementById(hid);
      if (!h || !visible(h)) continue;
      for (const p of h.querySelectorAll('p, span')) {
        const t = txt(p);
        if (t && !/^\d+\s*\/\s*\d+$/.test(t) && /invalid|inv[aá]lid|required|obrigat|enter a|insira|digite|must|deve|please|por favor/i.test(t))
          return dedupe(t);
      }
    }
    return '';
  };
  const placeholder = s => /^(select|selecione|choose|escolha)\b/i.test((s || '').trim());
  const resumeLike = el => !!el.closest('[class*="document-upload"], [class*="resume"], [data-test-document-upload]');
  const isReq = (els, raw) => els.some(e => e.required || e.getAttribute('aria-required') === 'true') || star(raw) || /\brequired\b|obrigat/i.test(raw || '');
  const snippet = el => el.outerHTML.replace(/\s+/g, ' ').slice(0, 200);
  const fileRx = /\.(pdf|docx?|rtf|txt)\b|\b(pdf|docx?)\b/i;
  const cardText = r => {                              // maior ancestral que contém SÓ este radio (o "card")
    let best = r.parentElement, p = r.parentElement;
    while (p && p !== dlg) { if (p.querySelectorAll('input[type=radio]').length !== 1) break; best = p; p = p.parentElement; }
    return ((best && best.innerText) || '') + ' ' + (r.getAttribute('aria-label') || '');
  };

  const out = [];
  const groups = new Map();
  const fieldsets = [...dlg.querySelectorAll('fieldset')];
  let n = 0, solo = 0;

  for (const el of dlg.querySelectorAll('input, select, textarea')) {
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || (tag === 'input' ? 'text' : tag)).toLowerCase();
    if (['hidden', 'file', 'submit', 'button', 'image', 'reset', 'search'].includes(type) || el.disabled) continue;
    if (resumeLike(el)) continue;

    if (type === 'radio' || type === 'checkbox') {
      const fs = el.closest('fieldset');
      if (!visible(fs || el.parentElement)) continue;
      const key = type + ':' + (fs ? 'fs' + fieldsets.indexOf(fs) : (el.name || 'solo' + (solo++)));
      if (!groups.has(key)) groups.set(key, {type, members: []});
      groups.get(key).members.push(el);
      continue;
    }
    if (!visible(el)) continue;

    const id = 't' + (n++);
    el.setAttribute('data-bot-id', id);
    const isSelect = tag === 'select';
    let options = [], current = el.value || '';
    if (isSelect) {
      options = [...el.options].filter(o => o.value !== '' && !placeholder(txt(o))).map(o => ({text: txt(o), value: o.value}));
      const sel = el.options[el.selectedIndex];
      current = sel && sel.value !== '' && !placeholder(txt(sel)) ? txt(sel) : '';
    }
    const raw = noErr(labelOf(el)) || noErr(nearLabel(el)) || noErr(legendText(el)) || noErr(prevText([el]));
    out.push({
      id, kind: isSelect ? 'select' : (tag === 'textarea' ? 'textarea' : 'text'), inputType: type,
      question: strip(raw), options, current, required: isReq([el], raw),
      typeahead: el.getAttribute('role') === 'combobox' || !!el.getAttribute('aria-autocomplete'),
      invalid: el.getAttribute('aria-invalid') === 'true' || !!errorOf(el), error: errorOf(el), html: snippet(el),
      maxlen: el.maxLength > 0 ? el.maxLength : 0, resume: false,
    });
  }

  for (const [, g] of groups) {
    const gid = 'g' + (n++);
    const first = g.members[0];
    const options = g.members.map((m, i) => {
      const mid = gid + '-' + i;
      m.setAttribute('data-bot-id', mid);
      const lab = (m.id && labels.find(l => l.htmlFor === m.id)) || m.closest('label') || rowOf(m);
      if (lab) lab.setAttribute('data-bot-label', mid);
      return {text: optText(m), id: mid, checked: m.checked};
    });
    const multi = g.members.length > 1;
    const optTexts = options.map(o => o.text);
    const raw = (g.type === 'radio' || multi)
      ? (noErr(legendText(first)) || noErr(groupFallback(g.members, optTexts)) || noErr(prevText(g.members)))
      : singleQ(first, g.members);
    out.push({
      id: gid, kind: g.type === 'radio' ? 'radio' : (multi ? 'checkbox_group' : 'checkbox'), inputType: g.type,
      question: strip(raw), options, current: options.filter(o => o.checked).map(o => o.text).join(', '),
      required: isReq(g.members, raw), typeahead: false,
      invalid: g.members.some(m => m.getAttribute('aria-invalid') === 'true'), error: errorOf(first), html: snippet(first),
      maxlen: 0, resume: g.type === 'radio' && g.members.some(m => fileRx.test(cardText(m))),
    });
  }
  return out;
}
""".replace('__MODAL__', MODAL_SEL)


DIAG_JS = r"""
() => {
  const visible = el => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const deepAll = (sel, root = document) => {
    const out = [...root.querySelectorAll(sel)];
    for (const el of root.querySelectorAll('*')) if (el.shadowRoot) out.push(...deepAll(sel, el.shadowRoot));
    return out;
  };
  const hosts = [];
  const walk = root => { for (const el of root.querySelectorAll('*')) if (el.shadowRoot) {
    hosts.push(el.tagName.toLowerCase() + (el.id ? '#' + el.id : '')); walk(el.shadowRoot); } };
  walk(document);
  const dialogs = deepAll('__MODAL__').map(d => ({
    cls: String(d.className).slice(0, 70), role: d.getAttribute('role'), visible: visible(d),
    fields: d.querySelectorAll('input, select, textarea').length }));
  return {url: location.href.slice(0, 90), shadowHosts: hosts.slice(0, 8), dialogs: dialogs.slice(0, 8)};
}
""".replace('__MODAL__', MODAL_SEL)


APPLY_DIAG_JS = r"""
() => {
  const visible = el => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const deepAll = (sel, root = document) => {
    const out = [...root.querySelectorAll(sel)];
    for (const el of root.querySelectorAll('*')) if (el.shadowRoot) out.push(...deepAll(sel, el.shadowRoot));
    return out;
  };
  return deepAll('button, a, [role="button"], [role="link"]').filter(visible).map(el => ({
    tag: el.tagName.toLowerCase(), role: el.getAttribute('role'),
    aria: (el.getAttribute('aria-label') || '').slice(0, 60),
    text: (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40)}))
    .filter(x => /apply|candidat/i.test(x.aria + ' ' + x.text)).slice(0, 8);
}
"""


@dataclass
class FillReport:
    status: str  # filled | no_questions | unknown | stuck | no_dialog | broken | error
    filled: list[tuple[str, str]] = field(default_factory=list)
    detail: str = ""

    def message(self) -> str:
        """Texto curto para o log (não contém conteúdo da página)."""
        if self.status == "filled":
            done = " | ".join(f"{q[:50]} => {a.replace(MULTI_SEP, ', ')[:60]}" for q, a in self.filled)
            return f"FILLED {len(self.filled)} field(s): {done}. Now click the Next / Review / Submit button."
        if self.status == "no_questions":
            return "NO_QUESTIONS: nothing to fill on this step. Click the Next / Review / Submit button."
        if self.status == "unknown":
            return (f'UNKNOWN: no answer for the required question "{self.detail[:120]}". '
                    "Close the dialog, click Discard and finish with status needs_review.")
        if self.status == "stuck":
            return (f'STUCK: the question "{self.detail[:120]}" keeps failing validation. '
                    "Close the dialog, click Discard and finish with status needs_review.")
        if self.status == "broken":
            return ("TOOL_BROKEN: the form reader cannot see the dialog. Do NOT call fill_form_questions again. "
                    "Close the dialog, click Discard and finish with status failed "
                    "(reason: form reader cannot see the dialog).")
        if self.status == "no_dialog":
            return "NO_DIALOG: the Easy Apply dialog is not open. Open it first by clicking Easy Apply."
        return f"ERROR: {self.detail}. Try calling the tool once more; if it fails again, discard and finish with status failed."


class FormFiller:
    def __init__(self, context, answerer: OllamaAnswerer, cfg):
        self.context = context        # playwright BrowserContext
        self.answerer = answerer
        self.cfg = cfg
        self.attempts: Counter[str] = Counter()
        self.no_dialog = 0
        self.rejected: set[str] = set()   # perguntas cuja resposta o formulário rejeitou

    def reset(self) -> None:
        """Chamar ao começar cada vaga."""
        self.attempts.clear()
        self.no_dialog = 0
        self.rejected.clear()

    async def open_easy_apply(self) -> str:
        """Clica em 'Easy Apply' da vaga selecionada e espera o modal abrir (sem depender do LLM)."""
        try:
            return await self._open_easy_apply()
        except Exception as e:  # noqa: BLE001
            log.exception("Falha ao abrir o Easy Apply")
            return f"ERROR: {type(e).__name__}: {str(e)[:160]}. Click the Easy Apply button yourself."

    async def _first_text(self, page, selectors) -> str:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if await loc.count():
                    text = " ".join((await loc.inner_text(timeout=1500)).split())
                    if text:
                        return text
            except Exception:  # noqa: BLE001
                continue
        return ""

    async def _open_easy_apply(self) -> str:
        for page in self.context.pages:
            if page.is_closed() or "linkedin.com" not in page.url:
                continue
            for role in ("button", "link"):                      # às vezes o Easy Apply é um <a>
                loc = page.get_by_role(role, name=EASY_APPLY_RX)
                for i in range(await loc.count()):
                    el = loc.nth(i)
                    if not await el.is_visible():
                        continue
                    title = await self._first_text(page, _TITLE_SELECTORS)
                    company = await self._first_text(page, _COMPANY_SELECTORS)
                    await el.scroll_into_view_if_needed()
                    await el.click(timeout=5000)
                    for _ in range(8):                           # espera o modal abrir
                        if (await self._find_modal())[0] is not None:
                            job = f"{title} @ {company}" if title else "read title/company from the page"
                            return f"OPENED ({job}). The Easy Apply dialog is open. Now call fill_form_questions."
                        await asyncio.sleep(1)
                    return "ERROR: clicked Easy Apply but the dialog did not appear. Click Easy Apply yourself."
        for page in self.context.pages:                          # ajuda a corrigir o nome do botão
            if not page.is_closed() and "linkedin.com" in page.url:
                try:
                    log.info("NOT_FOUND — botões com 'apply/candidat' na página: %s", await page.evaluate(APPLY_DIAG_JS))
                except Exception:  # noqa: BLE001
                    pass
                break
        return ("NOT_FOUND: no Easy Apply button for this job (already applied, or external Apply). "
                "Finish with status skipped.")

    async def fill_step(self) -> FillReport:
        try:
            return await self._fill_step()
        except Exception as e:  # noqa: BLE001
            log.exception("Falha ao preencher o formulário")
            return FillReport("error", detail=f"{type(e).__name__}: {str(e)[:160]}")

    # ------------------------------------------------------------------ interno
    async def _find_modal(self):
        for page in self.context.pages:
            if page.is_closed():
                continue
            for frame in list(getattr(page, "frames", None) or [page]):   # página + iframes
                try:
                    fields = await frame.evaluate(EXTRACT_JS)
                except Exception:  # noqa: BLE001
                    continue
                if fields is not None:
                    return frame, fields
        return None, None

    async def _diagnose(self) -> None:
        """Loga o que existe nas abas quando o modal não é encontrado (ajuda a corrigir seletores)."""
        for page in self.context.pages:
            if page.is_closed():
                continue
            try:
                log.warning("NO_DIALOG diagnóstico: %s", await page.evaluate(DIAG_JS))
            except Exception as e:  # noqa: BLE001
                log.warning("NO_DIALOG diagnóstico falhou em uma aba: %s", e)

    async def _fill_step(self) -> FillReport:
        for _ in range(4):                      # o modal pode ainda estar abrindo/animando
            page, fields = await self._find_modal()
            if page is not None:
                break
            await asyncio.sleep(1)
        if page is None:
            self.no_dialog += 1
            await self._diagnose()
            return FillReport("broken" if self.no_dialog >= 2 else "no_dialog")
        self.no_dialog = 0

        report = FillReport("no_questions")
        for f in fields:
            q, kind = f["question"].strip(), f["kind"]

            if kind == "checkbox" and FOLLOW.search(q):          # "Seguir empresa": desmarcar
                if f["current"]:
                    await self._set_checkbox(page, f["options"][0]["id"], False)
                continue
            if not q:
                if not f["current"]:
                    log.warning("  campo sem rótulo identificado (ignorado): %s", re.sub(r'(\svalue=)"[^"]*"', r'\1"***"', f.get("html", ""))[:170])
                continue
            if f.get("resume") or SKIP_QUESTION.search(q) or any(FILE_RX.search(o["text"]) for o in f["options"]):
                continue                                         # escolha de currículo: não é pergunta
            if f["current"] and not f["invalid"]:                # já preenchido (ex.: dados de contato)
                continue

            self.attempts[q] += 1
            if self.attempts[q] > 3:
                return FillReport("stuck", detail=q)

            options = [o["text"] for o in f["options"]]
            if kind == "checkbox":
                options = ["Yes", "No"]

            ask = q
            if f["current"] and f["invalid"]:                    # resposta anterior rejeitada pelo formulário
                self.answerer.forget(q, options)                 # não reaproveita a resposta errada do cache
                self.rejected.add(q)
                log.info("  campo rejeitado (%s): %s", f.get("error") or "inválido", q[:80])
                # Só tenta de novo quando o erro é de FORMATO (ex.: "enter a whole number"). Em qualquer outro
                # caso, insistir faz o modelo INVENTAR dados (ex.: um CPF falso): a vaga vai para revisão.
                if PERSONAL_ID.search(q) or not FORMAT_ERROR.search(f.get("error", "")):
                    return FillReport("unknown", detail=f"{q} (resposta rejeitada: {f.get('error') or 'inválida'})")
                ask = f'{q}\n(The form rejected the previous answer "{f["current"]}" with the error: {f["error"]})'

            # 1) SÓ a pergunta (+ opções) vai ao Ollama; 2) esperamos a resposta
            answer = await asyncio.to_thread(self.answerer.answer, ask, self._field_type(f), options)
            log.info("Pergunta: %s | Resposta: %s", q[:90], answer[:90])

            if answer == UNKNOWN:
                if f["required"] or f["invalid"]:
                    return FillReport("unknown", detail=q)
                continue                                         # opcional: deixa em branco

            # 3) escreve a resposta no campo
            try:
                await self._apply(page, f, answer)
            except Exception as e:  # noqa: BLE001 — um campo que falha NÃO derruba a vaga inteira
                log.warning("  não consegui preencher '%s': %s", q[:60], str(e)[:140])
                if f["required"] or f["invalid"]:
                    return FillReport("stuck", detail=q)
                continue
            report.filled.append((q, answer))
            await page.wait_for_timeout(250)

        if report.filled:
            report.status = "filled"
        return report

    @staticmethod
    def _field_type(f: dict) -> str:
        if f["kind"] == "text" and (f.get("inputType") == "number" or NUMBER_HINT.search(f.get("error", ""))):
            return "number"
        return {"select": "dropdown", "checkbox_group": "multi"}.get(f["kind"], f["kind"])

    @staticmethod
    async def _retag(page, bot_id: str) -> None:
        """O LinkedIn redesenha o formulário (ex.: após o blur de outro campo) e apaga os data-bot-id.
        Os ids são por posição, então rodar o EXTRACT_JS de novo recoloca os mesmos ids."""
        if await page.locator(f'[data-bot-id="{bot_id}"]').count():
            return
        for _ in range(3):
            try:
                await page.evaluate(EXTRACT_JS)
            except Exception as e:  # noqa: BLE001
                log.debug("retag falhou: %s", e)
            if await page.locator(f'[data-bot-id="{bot_id}"]').count():
                log.debug("  campo %s re-etiquetado após redesenho do formulário", bot_id)
                return
            await asyncio.sleep(0.7)

    async def _apply(self, page, f: dict, answer: str) -> None:
        kind = f["kind"]
        await self._retag(page, f["options"][0]["id"] if f["kind"] in ("radio", "checkbox", "checkbox_group")
                          and f["options"] else f["id"])
        loc = page.locator(f'[data-bot-id="{f["id"]}"]').first
        if kind in ("text", "textarea") and f.get("maxlen"):
            answer = answer[: f["maxlen"]]                       # campo com limite (ex.: contador 0/20)

        if kind in ("text", "textarea"):
            await loc.scroll_into_view_if_needed()
            if f["typeahead"]:                                   # ex.: cidade -> escolhe a 1ª sugestão
                await loc.fill("")
                await loc.press_sequentially(answer, delay=35)
                try:
                    opt = page.locator('[role="option"], .basic-typeahead__selectable').first
                    await opt.wait_for(state="visible", timeout=4000)
                    await opt.click()
                except Exception:  # noqa: BLE001
                    log.debug("Sem lista de sugestões para %s", f["question"])
            else:
                await loc.fill(answer)
            await loc.evaluate("e => e.blur()")                  # dispara a validação do LinkedIn

        elif kind == "select":
            opt = next((o for o in f["options"] if o["text"] == answer), None) or next(
                (o for o in f["options"] if o["text"].lower() == answer.lower()), None)
            if opt is None:
                raise ValueError(f"opção '{answer}' não existe no dropdown")
            await loc.select_option(value=opt["value"])
            await page.wait_for_timeout(300)
            if await loc.input_value() != opt["value"]:          # o formulário desfez a escolha: tenta de novo
                await loc.select_option(label=opt["text"])
                await loc.dispatch_event("change")

        elif kind == "radio":
            await self._set_checked(page, self._option(f, answer)["id"], True)

        elif kind == "checkbox_group":                           # várias caixas: "A || B || C"
            marked = 0
            for wanted in (w.strip() for w in answer.split(MULTI_SEP) if w.strip()):
                opt = self._option(f, wanted, required=False)
                if opt is not None:
                    await self._set_checked(page, opt["id"], True)
                    marked += 1
            if not marked:
                raise ValueError(f"nenhuma das opções '{answer[:60]}' existe no grupo")

        elif kind == "checkbox":
            await self._set_checkbox(page, f["options"][0]["id"], answer.strip().lower() in YES)

    @staticmethod
    def _option(f: dict, text: str, required: bool = True):
        opt = next((o for o in f["options"] if o["text"] == text), None) or next(
            (o for o in f["options"] if o["text"].lower() == text.lower()), None)
        if opt is None and required:
            raise ValueError(f"opção '{text[:60]}' não existe no grupo")
        return opt

    async def _set_checked(self, page, oid: str, want: bool) -> None:
        """Marca/desmarca um radio ou checkbox. Tenta: clique no rótulo/linha -> clique nativo via JS -> force."""
        await self._retag(page, oid)
        inp = page.locator(f'[data-bot-id="{oid}"]').first
        target = page.locator(f'[data-bot-label="{oid}"]').first
        if await inp.is_checked(timeout=5000) == want:
            return
        for how in ("rótulo", "js", "force"):
            try:
                if how == "rótulo":
                    if not await target.count():
                        continue
                    await target.click(timeout=3000)
                elif how == "js":
                    await inp.evaluate("e => e.click()")
                else:
                    await (inp.check(force=True) if want else inp.uncheck(force=True))
            except Exception as e:  # noqa: BLE001
                log.debug("marcar via %s falhou: %s", how, e)
            await self._retag(page, oid)
            if await inp.is_checked(timeout=5000) == want:
                return
        raise RuntimeError("não consegui marcar/desmarcar a opção")

    async def _set_checkbox(self, page, oid: str, want: bool) -> None:
        await self._set_checked(page, oid, want)
