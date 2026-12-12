"""Modo SCRIPTED: o código navega; o Ollama só responde perguntas.

Para cada vaga da lista:
    clica no card -> clica em Easy Apply -> em cada etapa do formulário:
    FormFiller lê as perguntas, manda SÓ o texto ao Ollama e escreve a resposta -> clica Next/Review/Submit.
Nenhum modelo lê a página: sem contexto gigante, sem timeouts, sem loops de agente.
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from asyncio import ensure_future

from form_filler import MODAL_SEL, FormFiller
from models import ScriptedResult
from store import JobStore

log = logging.getLogger("bot.scripted")

# Popup do LinkedIn quando acaba a cota diária do Easy Apply ("You reached today's Easy Apply limit")
LIMIT_RX = re.compile(
    r"easy apply limit|reached today.{0,3}s easy apply|limite (di[aá]rio )?(de|da) candidatura(s)? simplificada"
    r"|atingiu o limite.{0,60}candidatura(s)? simplificada", re.I
)
SENT_RX = re.compile(
    r"application (was )?sent|your application was sent|candidatura (foi )?enviada|sua candidatura foi enviada", re.I
)
# Classificação dos botões do modal pelo texto/aria-label (avaliada em JS, sem depender de role=dialog)
BTN_RX = {
    "submit": r"submit application|enviar candidatura|enviar solicita|^\s*submit\b",
    "review": r"^\s*(review|revisar)",
    "next": r"^\s*(next|continue|avan[cç]ar|continuar|pr[oó]xim)",
    "done": r"^\s*(done|conclu[ií]d)",
    "discard": r"^\s*(discard|descartar)",
    "close": r"dismiss|^\s*(close|fechar)|dispensar|ignorar|^\s*cancel",
}
NOT_LOGGED_RX = re.compile(r"/(login|uas/|checkpoint|authwall|signup)")

_DEEP = r"""
  const deepAll = (sel, root = document) => {
    const out = [...root.querySelectorAll(sel)];
    for (const el of root.querySelectorAll('*')) if (el.shadowRoot) out.push(...deepAll(sel, el.shadowRoot));
    return out;
  };
  const visible = el => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
"""

# Acha os cards de vaga e etiqueta cada um. O card atual tem componentkey="job-card-component-ref-<id>".
CARDS_JS = r"""
(selector) => {""" + _DEEP + r"""
  deepAll('[data-bot-card]').forEach(e => e.removeAttribute('data-bot-card'));
  const vw = window.innerWidth;
  let els = [], how = '';
  const known = selector ? [selector]
    : ['[componentkey^="job-card-component-ref-"]', 'li[data-occludable-job-id]', 'div.job-card-container',
       '[data-view-name="job-card"]', 'div[data-job-id]'];
  for (const sel of known) {
    const f = deepAll(sel).filter(visible);
    if (f.length) { els = f; how = sel; break; }
  }
  if (!els.length && !selector) {                     // heurística: botões grandes na coluna da esquerda
    how = 'heuristica';
    els = deepAll('[role="button"], li').filter(el => {
      if (!visible(el) || el.closest('header, nav')) return false;
      const r = el.getBoundingClientRect();
      const lines = (el.innerText || '').split('\n').map(s => s.trim()).filter(Boolean);
      return r.left < vw * 0.5 && r.width > 200 && r.width < vw * 0.55 && r.height > 70 && r.height < 320 && lines.length >= 2;
    });
    els = els.filter(el => !els.some(o => o !== el && el.contains(o)));   // só o elemento mais interno
  }
  const seenKeys = new Set();                           // sem duplicados por componentkey (fica o mais externo)
  els = els.filter(el => {
    const k = el.getAttribute('componentkey');
    if (!k) return true;
    if (seenKeys.has(k)) return false;
    seenKeys.add(k);
    return true;
  });
  els.sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top);
  const clean = t => t.replace(/^selected,\s*/i, '').replace(/\s*\((verified job|vaga verificada)\)\s*$/i, '').trim();
  const uniq = lines => { const out = [];
    for (const l of lines.map(clean).filter(Boolean)) if (!out.some(u => l.startsWith(u) || u.startsWith(l))) out.push(l);
    return out; };
  return els.map((el, i) => {
    const raw = (el.innerText || '').split('\n').map(s => s.trim()).filter(Boolean);
    const lines = uniq(raw);
    const key = el.getAttribute('componentkey') || '';
    const mk = key.match(/job-card-component-ref-(\d+)/);
    const a = el.querySelector('a[href*="/jobs/view/"]');
    const m = a && a.href.match(/\/jobs\/view\/(\d+)/);
    const holder = el.closest('[data-occludable-job-id], [data-job-id]') || el;
    const jobId = mk ? mk[1] : (m ? m[1] : (holder.getAttribute('data-occludable-job-id') || holder.getAttribute('data-job-id') || ''));
    el.setAttribute('data-bot-card', String(i));
    return {i, key, title: lines[0] || '', company: lines[1] || '', jobId, how,
            applied: raw.some(l => /^(applied|candidatou-se|candidatura enviada|you applied)\b/i.test(l)),
            text: raw.join(' | ').slice(0, 160)};
  });
}
"""

# Rola a lista de vagas (o contêiner com scroll próprio) para carregar mais cards.
SCROLL_JS = r"""
() => {""" + _DEEP + r"""
  const card = deepAll('[data-bot-card]').pop();
  let p = card ? card.parentElement : null;
  while (p) {
    const cs = getComputedStyle(p);
    if (/(auto|scroll)/.test(cs.overflowY) && p.scrollHeight > p.clientHeight + 5) break;
    p = p.parentElement;
  }
  if (!p) { const y = window.scrollY; window.scrollBy(0, innerHeight * 0.8); return window.scrollY !== y; }
  const before = p.scrollTop;
  p.scrollTop = before + p.clientHeight * 0.9;
  return p.scrollTop !== before;
}
"""

# Texto do modal aberto ('' = nenhum). Serve p/ saber se há modal e se a etapa mudou.
DIALOG_TEXT_JS = r"""
() => {""" + _DEEP + r"""
  const ds = deepAll('__MODAL__').filter(visible);
  const d = ds.find(x => x.querySelector('button, input, select, textarea')) || ds[0];
  return d ? (d.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 500) : '';
}
""".replace('__MODAL__', MODAL_SEL)

# Classifica TODOS os botões visíveis do(s) modal(is) e etiqueta cada um com data-bot-b.
# Atravessa shadow DOM; não depende de role=dialog nem do "nome acessível" do Playwright.
BUTTONS_JS = r"""
(rx) => {""" + _DEEP + r"""
  const R = {};
  for (const k in rx) R[k] = new RegExp(rx[k], 'i');
  deepAll('[data-bot-b]').forEach(e => e.removeAttribute('data-bot-b'));
  const strict = '[data-easy-apply-next-button], [data-live-test-easy-apply-next-button], ' +
    '[data-live-test-easy-apply-review-button], [data-live-test-easy-apply-submit-button], ' +
    'button[aria-label*="next step" i], button[aria-label*="Review your application" i], ' +
    'button[aria-label*="Submit application" i], button[aria-label*="próxima etapa" i], ' +
    'button[aria-label*="Enviar candidatura" i], button[aria-label*="Revisar sua candidatura" i]';
  const ds = deepAll('__MODAL__').filter(visible);
  const pairs = [];                                     // [elemento, modal a que pertence]
  if (ds.length) {
    for (const d of ds)
      for (const e of d.querySelectorAll('button, [role="button"], a, input[type="submit"]'))
        if (!pairs.some(x => x[0] === e)) pairs.push([e, d]);
  } else {
    for (const e of deepAll(strict)) pairs.push([e, null]);   // sem modal: só botões bem específicos
  }
  const out = [];
  let n = 0;
  for (const [el, d] of pairs) {
    if (!visible(el)) continue;
    const label = ((el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('title') || '') + ' ' +
                   (el.innerText || el.value || '')).replace(/\s+/g, ' ').trim();
    const disabled = !!el.disabled || el.getAttribute('aria-disabled') === 'true';
    let kind = '';
    for (const k of ['submit', 'review', 'next', 'done', 'discard', 'close']) if (R[k].test(label)) { kind = k; break; }
    if (!kind && !label && d) {                         // botão só com ícone no canto superior direito = fechar (X)
      const r = el.getBoundingClientRect(), dr = d.getBoundingClientRect();
      if (r.top - dr.top < 110 && dr.right - r.right < 110) kind = 'close';
    }
    el.setAttribute('data-bot-b', String(n));
    out.push({n, kind, label: label.slice(0, 70), disabled});
    n++;
  }
  return out;
}
""".replace('__MODAL__', MODAL_SEL)

# HTML do modal (para diagnóstico quando algo não funciona)
MODAL_HTML_JS = r"""
() => {""" + _DEEP + r"""
  const ds = deepAll('__MODAL__').filter(visible);
  const d = ds.find(x => x.querySelector('button, input, select, textarea')) || ds[0];
  return d ? d.outerHTML.slice(0, 250000) : '';
}
""".replace('__MODAL__', MODAL_SEL)

# Etapa de currículo: cada card tem um radio, um selo PDF/DOC e a data de envio. Marca o MAIS RECENTE
# (maior data; empate = o primeiro da lista). Se o marcado já é o mais novo, não mexe.
RESUME_JS = r"""
() => {""" + _DEEP + r"""
  const ds = deepAll('__MODAL__').filter(visible);
  const fileRx = /\.(pdf|docx?|rtf|txt)\b|\b(pdf|docx?)\b/i;
  const cands = [];
  for (const d of ds) for (const r of d.querySelectorAll('input[type=radio], [role="radio"]')) {
    let best = r.parentElement, p = r.parentElement;      // "card" = maior ancestral com SÓ este radio
    while (p && p !== d) {
      if (p.querySelectorAll('input[type=radio], [role="radio"]').length !== 1) break;
      best = p; p = p.parentElement;
    }
    const text = ((best && best.innerText) || '') + ' ' + (r.getAttribute('aria-label') || '');
    if (!fileRx.test(text)) continue;
    const m = text.match(/(\d{1,2})\/(\d{1,2})\/(\d{4})/);
    let ts = 0;
    if (m) { let a = +m[1], b = +m[2]; if (a > 12) [a, b] = [b, a]; ts = Date.UTC(+m[3], a - 1, b); }
    cands.push({r, best, ts, checked: !!r.checked || r.getAttribute('aria-checked') === 'true',
                text: text.replace(/\s+/g, ' ').trim().slice(0, 70)});
  }
  if (!cands.length) return {found: 0, selected: false};
  let newest = cands[0];
  for (const c of cands) if (c.ts > newest.ts) newest = c;
  if (newest.checked) return {found: cands.length, selected: true, text: newest.text};
  newest.r.click();
  if (!(newest.r.checked || newest.r.getAttribute('aria-checked') === 'true')) newest.best.click();
  return {found: cands.length, selected: false, clicked: true, text: newest.text,
          nowChecked: !!newest.r.checked || newest.r.getAttribute('aria-checked') === 'true'};
}
""".replace('__MODAL__', MODAL_SEL)

# Diagnóstico quando nenhum card é encontrado.
CARDS_DIAG_JS = r"""
() => {""" + _DEEP + r"""
  const btns = deepAll('[role="button"]').filter(visible).slice(0, 40).map(el => {
    const r = el.getBoundingClientRect();
    return {w: Math.round(r.width), h: Math.round(r.height), x: Math.round(r.left),
            t: (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 50)};
  });
  return {url: location.href.slice(0, 110), vw: innerWidth,
          jobLinks: deepAll('a[href*="/jobs/view/"]').length,
          dataJobIds: deepAll('[data-occludable-job-id], [data-job-id]').length,
          roleButtons: deepAll('[role="button"]').filter(visible).length,
          sample: btns.slice(0, 12)};
}
"""


def mask_personal(html: str) -> str:
    """Remove dados pessoais do HTML de diagnóstico (valores de campos e e-mails)."""
    html = re.sub(r'(\svalue=)"[^"]*"', r'\1"***"', html)
    html = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "***@***", html)
    return html


async def _first_visible(loc):
    try:
        for i in range(await loc.count()):
            el = loc.nth(i)
            if await el.is_visible():
                return el
    except Exception:  # noqa: BLE001
        pass
    return None


# O título da vaga aparece no painel da direita (metade direita da tela)?
PANEL_TITLE_JS = r"""
(title) => {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
  const want = norm(title);
  if (!want) return false;
  const vw = innerWidth;
  return [...document.querySelectorAll('h1, h2, h3, a, span, div')].some(el => {
    if (el.children.length > 3) return false;
    const r = el.getBoundingClientRect();
    return r.left > vw * 0.4 && r.width > 0 && r.height > 0 && norm(el.innerText) === want;
  });
}
"""


class ScriptedRunner:
    def __init__(self, cfg, host, filler: FormFiller, store: JobStore, stats):
        self.cfg, self.host, self.filler, self.store, self.stats = cfg, host, filler, store, stats
        self.page = None
        self.list_url = ""
        self.seen: set[str] = set()
        self.debug_dir = cfg.data_dir / "debug"
        self.stop_all = False          # True = não passar para a próxima URL (limite, falhas, máx. de vagas)

    # ------------------------------------------------------------------ loop principal
    async def run(self) -> None:
        cfg = self.cfg
        ctx = self.host.context
        self.page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        if hasattr(self.page, "on"):                       # aceita diálogos nativos (ex.: 'sair da página?')
            self.page.on("dialog", lambda d: ensure_future(d.accept()))
        failures = 0

        for page_idx in range(cfg.max_pages):
            url = cfg.page_url(page_idx)
            log.info("=== Página %d/%d: %s", page_idx + 1, cfg.max_pages, url)
            cards = await self._open_list(url)
            if not cards:
                if page_idx > 0:                                   # passou da última página: fim normal
                    log.info("Fim dos resultados da busca (página %d vazia).", page_idx + 1)
                    break
                await self._diagnose_no_cards()
                if page_idx == 0:
                    log.error("Nenhuma vaga encontrada na lista. Veja o diagnóstico acima (ou use card_selector no config).")
                    return
                break

            idle_scrolls = 0
            while True:
                if self.stats["applied"] + self.stats["dry_run"] >= cfg.max_applications:
                    log.info("Limite de %d vagas atingido.", cfg.max_applications)
                    self.stop_all = True
                    return
                todo = [c for c in cards if self._sig(c) not in self.seen]
                if not todo:                                       # acabaram os visíveis: rola p/ carregar mais
                    if idle_scrolls >= 2 or not await self.page.evaluate(SCROLL_JS):
                        break
                    idle_scrolls += 1
                    await self.page.wait_for_timeout(1500)
                    cards = await self._scan()
                    continue
                idle_scrolls = 0

                card = todo[0]
                self.seen.add(self._sig(card))
                label = f'{card["title"]} @ {card["company"]}'
                if card["applied"]:
                    log.info("Ignorada (Applied): %s", label)
                    self.stats["ignored_applied"] += 1
                    continue
                if (why := cfg.skip_reason(card["title"], card["company"])):
                    log.info("Ignorada (filtro: %s): %s", why, label)       # não grava: mudar o filtro volta a valer
                    self.stats["ignored_filter"] += 1
                    continue
                if card["jobId"] and self.store.known(JobStore.key("", "", card["jobId"])):
                    log.info("Já tratada antes: %s", label)
                    continue

                log.info(">>> %s", label)
                result = await self._process_safely(card)
                if result.status == "limit_reached":                 # cota do LinkedIn: a vaga NÃO é gravada
                    self.stats["limit_reached"] += 1
                    log.warning("[LIMITE] O LinkedIn informou que o limite diário do Easy Apply foi atingido. "
                                "Encerrando; rode de novo amanhã (a vaga \"%s\" será tentada de novo).", label)
                    self.stop_all = True
                    return
                if result.status != "dry_run":
                    self.store.add(result)
                self.stats[result.status] += 1
                failures = failures + 1 if result.status == "failed" else 0
                log.info("[%s] %s — %s", result.status.upper(), label, result.reason)

                if failures >= cfg.max_consecutive_failures:
                    log.error("%d falhas seguidas — abortando por segurança.", failures)
                    self.stop_all = True
                    return
                await asyncio.sleep(random.uniform(*cfg.delay_between_jobs) if result.status == "applied"
                                    else random.uniform(2, 5))

                cards = await self._scan()
                if not cards:                                      # saímos da lista (ex.: Easy Apply navegou)
                    cards = await self._open_list(url)

    # ------------------------------------------------------------------ lista de vagas
    @staticmethod
    def _sig(card: dict) -> str:
        return card["jobId"] or f'{card["title"]}|{card["company"]}'.lower()

    async def _scan(self) -> list[dict]:
        try:
            return await self.page.evaluate(CARDS_JS, getattr(self.cfg, "card_selector", None) or "")
        except Exception as e:  # noqa: BLE001
            log.debug("scan falhou: %s", e)
            return []

    async def _goto(self, url: str) -> bool:
        """Abre a URL. O LinkedIn às vezes trava ao carregar (ex.: página alta de resultados):
        tenta 2 vezes; se não abrir, devolve False em vez de derrubar a execução inteira."""
        for attempt in (1, 2):
            try:
                await self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
                return True
            except Exception as e:  # noqa: BLE001
                log.warning("Página não carregou (tentativa %d/2): %s", attempt, str(e).splitlines()[0])
                await asyncio.sleep(5)
        return False

    async def _open_list(self, url: str) -> list[dict]:
        self.list_url = url
        if not await self._goto(url):
            log.warning("Desisti desta página de resultados; seguindo para a próxima busca.")
            return []
        if NOT_LOGGED_RX.search(self.page.url):
            log.warning("Sessão do LinkedIn expirou.")
            await self.host.ensure_login(force=True)
            if not await self._goto(url):
                return []
        for _ in range(20):                                        # espera os cards aparecerem
            cards = await self._scan()
            if cards:
                log.info("%d cards na lista (detecção: %s)", len(cards), cards[0].get("how"))
                return cards
            await asyncio.sleep(1)
        return []

    async def _diagnose_no_cards(self) -> None:
        await self._shot("sem-cards")
        try:
            log.error("DIAGNÓSTICO (nenhum card): %s", await self.page.evaluate(CARDS_DIAG_JS))
        except Exception as e:  # noqa: BLE001
            log.error("diagnóstico falhou: %s", e)

    # ------------------------------------------------------------------ uma vaga
    def _card_loc(self, card: dict):
        """Localizador ESTÁVEL do card (componentkey sobrevive aos redesenhos da lista)."""
        if card.get("key"):
            return self.page.locator(f'[componentkey="{card["key"]}"]').first
        return self.page.locator(f'[data-bot-card="{card["i"]}"]').first

    async def _click_card(self, card: dict) -> None:
        last = ""
        for attempt in range(3):
            try:
                await self._card_loc(card).click(timeout=6000)
                return
            except Exception as e:  # noqa: BLE001
                last = str(e).splitlines()[0][:150]
                log.debug("clique no card falhou (%d/3): %s", attempt + 1, last)
                if "intercepts pointer events" in str(e):          # há um modal por cima
                    await self._discard()
                fresh = await self._scan()                         # a lista foi redesenhada: acha o card de novo
                card = next((c for c in fresh if self._sig(c) == self._sig(card)), card)
                await asyncio.sleep(1)
        raise RuntimeError(f"não consegui clicar no card: {last}")

    async def _wait_panel(self, card: dict, tries: int = 6) -> bool:
        """True quando o painel da direita mostra ESTA vaga (id na URL ou título no painel)."""
        for _ in range(tries):
            m = re.search(r"currentJobId=(\d+)", self.page.url)
            if card["jobId"] and m:
                if m.group(1) == card["jobId"]:
                    return True
            elif await self.page.evaluate(PANEL_TITLE_JS, card["title"]):
                return True
            await self.page.wait_for_timeout(1500)
        return False

    async def _process_safely(self, card: dict) -> ScriptedResult:
        try:
            return await self._process(card)
        except Exception as e:  # noqa: BLE001
            log.exception("Erro ao processar a vaga")
            await self._shot("erro-vaga")
            await self._discard()
            return ScriptedResult(status="failed", title=card["title"], company=card["company"],
                                  job_id=card["jobId"], reason=f"{type(e).__name__}: {str(e)[:120]}")

    async def _process(self, card: dict) -> ScriptedResult:
        page = self.page
        if await self._is_open():                                  # modal esquecido aberto bloqueia os cliques
            log.warning("  havia um modal aberto; fechando antes de continuar")
            await self._discard()
        await self._click_card(card)
        await page.wait_for_timeout(2500)                          # painel direito carrega

        job_id = card["jobId"]
        if not job_id and (m := re.search(r"currentJobId=(\d+)", page.url)):
            job_id = m.group(1)

        def result(status: str, reason: str = "") -> ScriptedResult:
            return ScriptedResult(status=status, title=card["title"], company=card["company"],
                                  job_id=job_id, reason=reason)

        # O painel da direita às vezes continua mostrando a vaga ANTERIOR (o clique não "pegou").
        # Sem esta checagem, o bot olharia a vaga errada (ex.: "Application submitted" -> "sem Easy Apply").
        if not await self._wait_panel(card):
            await self._click_card(card)
            if not await self._wait_panel(card):
                await self._shot("painel-outra-vaga")
                return result("failed", "o painel não abriu esta vaga (mostrava outra)")

        if job_id and self.store.known(JobStore.key("", "", job_id)):
            return result("skipped", "já tratada em execução anterior")

        self.filler.reset()
        msg = await self.filler.open_easy_apply()
        for _ in range(3):                                         # painel lento: o botão ainda não apareceu
            if not msg.startswith("NOT_FOUND"):
                break
            await page.wait_for_timeout(2500)
            msg = await self.filler.open_easy_apply()
        if await self._limit_reached():
            return result("limit_reached", "limite diário do Easy Apply atingido")
        if msg.startswith("NOT_FOUND"):
            await self._shot("sem-easy-apply")
            return result("skipped", "sem Easy Apply (já aplicada ou candidatura externa)")
        if msg.startswith("ERROR"):
            if (await self._buttons())[1]:                         # o leitor não confirmou, mas há botões
                log.warning("  open_easy_apply não confirmou o modal, mas há botões; sigo em frente")
            else:
                await self._shot("abrir-easy-apply")
                await self._dump_modal("abrir-easy-apply")
                await self._discard()
                return result("failed", msg[:120])

        status, reason = await self._run_dialog()
        return result(status, reason)

    # ------------------------------------------------------------------ formulário Easy Apply
    def _frames(self) -> list:
        return list(getattr(self.page, "frames", None) or [self.page])

    async def _modal(self):
        """(frame, texto) do primeiro frame (página ou iframe) com modal visível."""
        for fr in self._frames():
            try:
                text = await fr.evaluate(DIALOG_TEXT_JS)
            except Exception:  # noqa: BLE001
                continue
            if text:
                return fr, text
        return None, ""

    async def _dialog_text(self) -> str:
        return (await self._modal())[1]

    async def _buttons(self):
        """(frame, [botões classificados]) do primeiro frame que tem botões de modal."""
        for fr in self._frames():
            try:
                btns = await fr.evaluate(BUTTONS_JS, BTN_RX)
            except Exception:  # noqa: BLE001
                continue
            if btns:
                return fr, btns
        return None, []

    @staticmethod
    def _pick(btns: list, kinds: tuple):
        for kind in kinds:
            for b in btns:
                if b["kind"] == kind:
                    return b
        return None

    async def _click(self, fr, b: dict) -> bool:
        loc = fr.locator(f'[data-bot-b="{b["n"]}"]').first
        try:
            await loc.scroll_into_view_if_needed()
            await loc.click(timeout=4000)
            return True
        except Exception as e:  # noqa: BLE001
            log.debug("click normal falhou (%s); tentando click via JS", e)
        try:
            await loc.evaluate("e => e.click()")
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("não consegui clicar em '%s': %s", b["label"], e)
            return False

    async def _is_open(self) -> bool:
        return bool((await self._modal())[1]) or bool((await self._buttons())[1])

    async def _run_dialog(self) -> tuple[str, str]:
        stuck = 0          # sem botão / botão desabilitado (modal ainda carregando?)
        no_advance = 0     # clicou e a etapa não mudou (erro de validação?)
        no_btn_since = 0.0 # quando o modal ficou sem nenhum botão de avançar
        for step in range(getattr(self.cfg, "max_dialog_steps", 12) + 10):   # +10: voltas esperando o modal carregar
            if await self._limit_reached():
                return "limit_reached", "limite diário do Easy Apply atingido"
            rep = await self.filler.fill_step()                    # lê perguntas -> Ollama -> escreve respostas
            log.info("  etapa %d: %s", step + 1, rep.message()[:140])

            if rep.status in ("unknown", "stuck"):
                return await self._abort("needs_review", f"pergunta sem resposta: {rep.detail[:100]}")
            if rep.status == "error":
                return await self._abort("failed", rep.detail)
            if rep.status in ("no_dialog", "broken"):
                log.warning("  o leitor de perguntas não viu o modal; sigo só com os botões")

            await self._ensure_resume()
            fr, btns = await self._buttons()
            b = self._pick(btns, ("submit", "review", "next"))

            if b is None:
                if await self._sent():
                    await self._dismiss_done()
                    return "applied", ""
                no_btn_since = no_btn_since or time.monotonic()
                # o modal pode ficar vários segundos só com o "carregando": espera por TEMPO, não por tentativas
                if time.monotonic() - no_btn_since > 20:
                    log.warning("  botões visíveis no modal: %s", [(x["kind"] or "?", x["label"]) for x in btns])
                    await self._dump_modal("sem-botao")
                    return await self._abort("failed", "nenhum botão Next/Review/Submit encontrado")
                await asyncio.sleep(1.5)
                continue

            no_btn_since = 0.0
            if b["disabled"]:
                log.info("  botão '%s' desabilitado (campo obrigatório vazio?)", b["label"])
                stuck += 1
                if stuck >= 3:
                    await self._dump_modal("botao-desabilitado")
                    return await self._abort("failed", f"botão '{b['label'][:30]}' desabilitado")
                await asyncio.sleep(1.5)
                continue

            if b["kind"] == "submit":
                if self.cfg.dry_run:
                    await self._shot("dry-run-submit")
                    await self._discard()
                    return "dry_run", "chegou em Submit; descartada (dry-run)"
                log.info("  clicando em '%s'", b["label"])
                await self._click(fr, b)
                if await self._wait_sent():
                    await self._dismiss_done()
                    return "applied", ""
                await self._dump_modal("envio-nao-confirmado")
                return await self._abort("failed", "envio não confirmado")

            before = await self._dialog_text()
            log.info("  clicando em '%s'", b["label"])
            await self._click(fr, b)
            changed = False
            for _ in range(8):                                     # espera a etapa trocar (até ~6s)
                await asyncio.sleep(0.75)
                if await self._dialog_text() != before:
                    changed = True
                    break
            if not changed:                                        # a etapa não mudou (validação?)
                no_advance += 1
                if no_advance >= 3:
                    await self._dump_modal("etapa-nao-avancou")
                    if self.filler.rejected:                       # resposta recusada: falta dado ao Modelfile
                        return await self._abort("needs_review", "resposta rejeitada pelo formulário: "
                                                 + "; ".join(sorted(self.filler.rejected))[:100])
                    return await self._abort("failed", "etapa não avançou (erro de validação?)")
            else:
                stuck = no_advance = 0
        return await self._abort("failed", "excesso de etapas no formulário")

    async def _abort(self, status: str, reason: str) -> tuple[str, str]:
        await self._shot(f"{status}-{reason[:20]}")
        await self._discard()
        return status, reason

    async def _ensure_resume(self) -> None:
        for fr in self._frames():
            try:
                info = await fr.evaluate(RESUME_JS)
            except Exception:  # noqa: BLE001
                continue
            if info.get("clicked"):
                log.info("  currículo: selecionei o mais recente (%s)", info.get("text", "")[:50])
            if info.get("found"):
                return

    async def _sent(self) -> bool:
        if SENT_RX.search((await self._modal())[1]):
            return True
        try:
            return await _first_visible(self.page.get_by_text(SENT_RX)) is not None
        except Exception:  # noqa: BLE001
            return False

    async def _wait_sent(self, seconds: int = 10) -> bool:
        for _ in range(seconds):
            if await self._sent():
                return True
            await asyncio.sleep(1)
        return False

    async def _limit_reached(self) -> bool:
        """True se o popup de limite diário do Easy Apply está na tela (e fecha o popup)."""
        try:
            if not LIMIT_RX.search((await self._modal())[1] or ""):
                return False
        except Exception:  # noqa: BLE001
            return False
        await self._shot("limite-easy-apply")
        try:
            btn = await _first_visible(self.page.get_by_role("button", name=re.compile(r"^\s*(got it|entendi|ok)\b", re.I)))
            if btn is not None:
                await btn.click(timeout=3000)
            else:
                await self.page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001
            await self.page.keyboard.press("Escape")
        await asyncio.sleep(1)
        return True

    async def _dismiss_done(self) -> None:
        fr, btns = await self._buttons()
        b = self._pick(btns, ("done", "close"))
        if b is not None:
            await self._click(fr, b)
        else:
            await self.page.keyboard.press("Escape")
        await asyncio.sleep(1)

    async def _discard(self) -> None:
        """Fecha o modal e confirma 'Discard' (sem salvar rascunho). Último recurso: recarrega a lista."""
        for _ in range(4):
            if not await self._is_open():
                return
            fr, btns = await self._buttons()
            b = self._pick(btns, ("discard", "close"))
            if b is not None:
                await self._click(fr, b)
            else:
                await self.page.keyboard.press("Escape")
            await asyncio.sleep(1)
        if await self._is_open():
            log.warning("Não consegui fechar o modal; recarregando a lista de vagas.")
            await self._dump_modal("nao-fechou")
            try:
                await self.page.goto(self.list_url, wait_until="domcontentloaded")
                await asyncio.sleep(2)
            except Exception as e:  # noqa: BLE001
                log.warning("recarregar falhou: %s", e)

    async def _dump_modal(self, tag: str) -> None:
        """Salva o HTML real do modal em data/debug/ (para eu ajustar os seletores)."""
        try:
            self.debug_dir.mkdir(parents=True, exist_ok=True)
            for fr in self._frames():
                try:
                    html = await fr.evaluate(MODAL_HTML_JS)
                except Exception:  # noqa: BLE001
                    continue
                if html:
                    path = self.debug_dir / f"{time.strftime('%H%M%S')}_{tag}.html"
                    path.write_text(mask_personal(html), "utf-8")
                    log.info("  HTML do modal salvo em %s", path)
                    return
            log.info("  nenhum modal encontrado em %d frame(s): %s", len(self._frames()),
                     [getattr(f, "url", "?")[:70] for f in self._frames()])
        except Exception as e:  # noqa: BLE001
            log.debug("dump falhou: %s", e)

    async def _shot(self, tag: str) -> None:
        try:
            self.debug_dir.mkdir(parents=True, exist_ok=True)
            name = re.sub(r"[^a-z0-9]+", "-", tag.lower())[:40].strip("-")
            path = self.debug_dir / f"{time.strftime('%H%M%S')}_{name}.png"
            await self.page.screenshot(path=str(path))
            log.info("  screenshot: %s", path)
        except Exception as e:  # noqa: BLE001
            log.debug("screenshot falhou: %s", e)
