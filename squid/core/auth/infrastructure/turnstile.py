"""Cloudflare Turnstile, which tells a person in a browser from a script without asking them to sign in."""

import httpx

from squid.core.errors import ServiceUnavailableError

_SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


class Turnstile:
    """Checks the tokens that Turnstile's widget puts in a page's form.

    A token passes once, within five minutes of the browser getting it. Cloudflare's test secret
    `1x0000000000000000000000000000000AA` passes every token, and `2x0000000000000000000000000000000AA`
    none.
    """

    def __init__(self, secret: str, http: httpx.AsyncClient) -> None:
        self._secret = secret
        self._http = http

    async def passes(self, token: str) -> bool:
        """Whether Cloudflare issued `token` to a browser it believes a person is using.

        Raises:
            ServiceUnavailableError: Cloudflare could not be asked.
        """
        try:
            response = await self._http.post(_SITEVERIFY_URL, data={"secret": self._secret, "response": token})
            response.raise_for_status()
            return response.json().get("success") is True
        except (httpx.HTTPError, ValueError) as error:
            raise ServiceUnavailableError from error
