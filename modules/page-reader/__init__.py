"""Register the local page reader as a Hermes web_extract provider."""


def register(ctx) -> None:
    from agent.web_search_provider import WebSearchProvider

    from .reader import read_page

    class PageReader(WebSearchProvider):
        @property
        def name(self) -> str:
            return "page-reader"

        def is_available(self) -> bool:
            return True

        def supports_search(self) -> bool:
            return False

        def supports_extract(self) -> bool:
            return True

        def extract(self, urls, **kwargs):
            from utils.url_safety import create_ssrf_safe_client, is_safe_url

            # Connect-time guard: private, loopback and tailnet addresses are refused on every hop.
            with create_ssrf_safe_client(timeout=15.0, trust_env=False, follow_redirects=False) as client:
                return [read_page(client, url, is_safe_url) for url in list(urls)[:3]]

    ctx.register_web_search_provider(PageReader())
