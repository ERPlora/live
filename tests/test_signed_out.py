"""A request without a session (it ended, or there never was one) is told so in the person's language, the same at the
live stream's door and at the API's routes.

This module is also the URLconf of its own tests: the live stream plus an API whose only route nobody can pass.
"""

import pytest
from django.urls import path
from django.utils import translation
from live.live_view import live_stream
from live.ninja import install_error_handlers
from ninja import NinjaAPI

from tests.live_helpers import encode_subs, host_client
from tests.testapp.live_context import LiveTestContextBuilder

pytestmark = pytest.mark.django_db(transaction=True)

api = NinjaAPI(urls_namespace="live-test-signed-out", auth=lambda request: None)
install_error_handlers(api)


@api.get("/closed")
def closed(request):
    return {"ok": True}


urlpatterns = [path("api/live", live_stream), path("api/", api.urls)]

SENTENCE = {"en": "Sign in to continue.", "es": "Inicia sesión para continuar."}
LIST = {"id": "list", "op": "testapp.thing.list", "params": {}}


@pytest.fixture(autouse=True)
def signed_out_settings(settings):
    settings.ROOT_URLCONF = __name__
    settings.MIDDLEWARE = [*settings.MIDDLEWARE, "django.middleware.locale.LocaleMiddleware"]
    settings.LIVE = {**settings.LIVE, "context_builder": "tests.testapp.live_context.LiveTestContextBuilder"}
    settings.ALLOWED_HOSTS = [".localhost", "testserver"]
    LiveTestContextBuilder.reset()
    yield
    LiveTestContextBuilder.reset()


@pytest.mark.parametrize("language", ["en", "es"])
async def test_the_live_stream_tells_whoever_has_no_session_to_sign_in_in_their_language(language):
    with translation.override("en"):
        response = await host_client().get(
            "/api/live",
            {"s": encode_subs([LIST])},
            headers={"host": "a.localhost", "Accept-Language": language},
        )

    assert response.status_code == 401
    assert response.json() == {"error": {"code": "unauthorized", "message": SENTENCE[language]}}


@pytest.mark.parametrize("language", ["en", "es"])
def test_a_route_tells_whoever_has_no_session_to_sign_in_in_their_language(client, language):
    with translation.override("en"):
        response = client.get("/api/closed", headers={"Accept-Language": language})

    assert response.status_code == 401
    assert response.json() == {"error": {"code": "unauthorized", "message": SENTENCE[language]}}
