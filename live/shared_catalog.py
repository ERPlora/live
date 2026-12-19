"""The contract of the `shared` schema of the `saas` database.

The SaaS owns the tables and their migrations (its `apps` app); the Hub writes them through a
mirror with managed = False (its `shared` app). Both name the schema in db_table, already quoted.
"""

from django.db import models

from live.models import UUIDModel

APP_TABLE = '"shared"."app"'
APP_DOC_TABLE = '"shared"."app_doc"'
DOC_LANGUAGES = ("es", "en")


class AbstractApp(models.Model):
    id = models.CharField(primary_key=True, max_length=63)
    name_en = models.CharField(max_length=80)
    name_es = models.CharField(max_length=80)
    summary_en = models.CharField(max_length=120)
    summary_es = models.CharField(max_length=120)
    description_en = models.TextField()
    description_es = models.TextField()
    icon = models.CharField(max_length=100)
    icon_svg = models.TextField()
    # No choices: the SaaS tolerates a category it does not know.
    category = models.CharField(max_length=20)
    premium = models.BooleanField()
    requires = models.JSONField(default=list)
    verticals = models.JSONField(default=list)
    listed = models.BooleanField()
    hub_version = models.CharField(max_length=64)
    registered_at = models.DateTimeField()
    # The app's YouTube video id by language (its Help.videos). db_default: the SaaS adds the column before the Hub that
    # writes it, and the running Hub still inserts its apps without it.
    videos = models.JSONField(default=dict, db_default={})
    # The short videos of each of its tasks (its Help.flow_videos), by flow id and then by language. db_default, as videos.
    flow_videos = models.JSONField(default=dict, db_default={})

    class Meta:
        abstract = True


class AbstractAppDoc(UUIDModel):
    # A relative name: each project's concrete AppDoc points at its own App.
    app = models.ForeignKey("App", on_delete=models.PROTECT, related_name="docs")
    lang = models.CharField(
        max_length=8, choices=[(code, code) for code in DOC_LANGUAGES]
    )
    markdown = models.TextField()
    source_hash = models.CharField(max_length=64)
    updated_at = models.DateTimeField()

    class Meta:
        abstract = True
