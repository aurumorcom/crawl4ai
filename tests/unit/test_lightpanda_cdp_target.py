import asyncio

from crawl4ai import BrowserConfig
from crawl4ai.browser_manager import BrowserManager


class FakePage:
    pass


class FakeContext:
    def __init__(self):
        self.pages = [FakePage()]
        self.created = []

    async def new_page(self):
        page = FakePage()
        self.created.append(page)
        self.pages.append(page)
        return page


class FakeLogger:
    def warning(self, *args, **kwargs):
        return None


def test_external_cdp_always_creates_real_page(monkeypatch):
    manager = BrowserManager(
        browser_config=BrowserConfig(
            browser_backend="lightpanda",
            browser_mode="custom",
            use_managed_browser=True,
            cdp_url="ws://127.0.0.1:9222",
        ),
        logger=FakeLogger(),
    )
    manager.default_context = FakeContext()
    manager._browser_endpoint_key = "cdp:http://127.0.0.1:9222"
    manager._stealth_adapter = None
    manager._page_lock = asyncio.Lock()
    manager._cleanup_expired_sessions = lambda: None

    page, context = asyncio.run(manager.get_page(type("RunConfig", (), {"session_id": None})()))

    assert context is manager.default_context
    assert context.created
    assert page is context.created[0]
    assert page is not context.pages[0]
