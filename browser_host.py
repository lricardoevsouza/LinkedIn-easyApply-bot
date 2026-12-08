"""Abre UM Chromium com perfil persistente (Playwright).

- O login do LinkedIn fica salvo em browser_profile/: você entra UMA vez e nunca mais.
  O bot não lê nem guarda e-mail/senha; só verifica se existe o cookie de sessão (li_at).
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

from config import Config

log = logging.getLogger("bot.browser")

LOGIN_URL = "https://www.linkedin.com/login"
LOGIN_TIMEOUT_S = 600


class BrowserHost:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.context = None
        self._pw = None

    async def start(self) -> None:
        from playwright.async_api import async_playwright

        self.cfg.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw = await async_playwright().start()
        kwargs: dict = dict(
            user_data_dir=str(self.cfg.profile_dir),
            headless=self.cfg.headless,
            viewport={"width": 1280, "height": 800},
        )
        if self.cfg.chrome_path:
            kwargs["executable_path"] = self.cfg.chrome_path
        elif self.cfg.browser_channel:
            kwargs["channel"] = self.cfg.browser_channel   # ex.: "chrome" usa o Chrome já instalado
        elif self.cfg.headless:
            # Mesmo Chromium da janela visível (o "headless shell" padrão grava o perfil de outro jeito
            # e o LinkedIn derruba a sessão).
            kwargs["channel"] = "chromium"
        self.context = await self._pw.chromium.launch_persistent_context(**kwargs)
        if self.cfg.headless:
            # Sem janela o navegador se identifica como "HeadlessChrome"; o LinkedIn desloga. Usa o nome normal.
            page = self.context.pages[0] if self.context.pages else await self.context.new_page()
            ua = await page.evaluate("navigator.userAgent")
            if "HeadlessChrome" in ua:
                await self.context.close()
                kwargs["user_agent"] = ua.replace("HeadlessChrome", "Chrome")
                self.context = await self._pw.chromium.launch_persistent_context(**kwargs)
        log.info("Browser aberto")

    async def has_session(self) -> bool:
        """True se o perfil já tem uma sessão logada do LinkedIn (cookie li_at; o valor nunca é lido/logado)."""
        cookies = await self.context.cookies("https://www.linkedin.com")
        return any(c["name"] == "li_at" and c.get("value") for c in cookies)

    async def ensure_login(self, force: bool = False) -> None:
        """Usa a sessão salva. Só se NÃO houver (ou expirou) abre o login e espera você entrar na janela."""
        if force:
            await self.context.clear_cookies(domain=re.compile(r"linkedin\.com$"))  # descarta sessão expirada
        elif await self.has_session():
            log.info("Sessão do LinkedIn encontrada no perfil — nenhum login necessário.")
            return

        if self.cfg.headless:
            raise SystemExit("Sem login salvo. Rode uma vez SEM --headless para entrar no LinkedIn.")

        page = self.context.pages[0] if self.context.pages else await self.context.new_page()
        await page.goto(LOGIN_URL, wait_until="domcontentloaded")
        print("\n>> Sem login salvo. Entre no LinkedIn na janela do navegador (só desta vez). "
              "O bot continua sozinho assim que detectar o login...")
        deadline = time.monotonic() + LOGIN_TIMEOUT_S
        while time.monotonic() < deadline:
            if await self.has_session():
                await asyncio.sleep(3)          # deixa o LinkedIn terminar de gravar a sessão
                log.info("Login detectado e salvo no perfil.")
                return
            await asyncio.sleep(2)
        raise SystemExit("Tempo esgotado esperando o login (10 min).")

    async def close(self) -> None:
        """Fecha tudo sem estourar erro se o navegador já foi fechado (ex.: Ctrl+C)."""
        try:
            if self.context:
                await self.context.close()
        except Exception as e:  # noqa: BLE001
            log.debug("context.close: %s", e)
        try:
            if self._pw:
                await self._pw.stop()
        except Exception as e:  # noqa: BLE001
            log.debug("playwright.stop: %s", e)
