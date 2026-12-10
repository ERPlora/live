"""Models of the live package: UUIDv7 keys and the outbox event."""

import uuid
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection, models
from django.utils import translation
from live.models import OutboxEvent, UUIDModel


def make_event(**overrides):
    fields = {"scope_kind": "hub", "scope_key": "a", "name": "testapp.thing.created"}
    return OutboxEvent(**{**fields, **overrides})


def test_uuid_model_is_abstract_with_a_uuid_primary_key():
    assert UUIDModel._meta.abstract
    pk = OutboxEvent._meta.pk

    assert isinstance(pk, models.UUIDField)
    assert pk.name == "id"
    assert pk.default is uuid.uuid7
    assert not pk.editable


def test_primary_key_is_a_uuid7():
    assert make_event().pk.version == 7


def test_uuid_model_gives_every_record_an_empty_custom_data_by_default():
    field = UUIDModel._meta.get_field("custom_data")

    assert isinstance(field, models.JSONField)
    assert field.blank
    assert not field.null
    assert field.default is dict
    assert field.has_db_default()
    assert field.db_default == {}
    assert OutboxEvent._meta.get_field("custom_data").model is OutboxEvent


def test_custom_data_is_written_by_operations_never_by_a_form_or_the_admin():
    assert not UUIDModel._meta.get_field("custom_data").editable


def test_custom_data_is_named_in_both_languages():
    field = UUIDModel._meta.get_field("custom_data")

    with translation.override("en"):
        assert str(field.verbose_name) == "custom data"
    with translation.override("es"):
        assert str(field.verbose_name) == "datos personalizados"


@pytest.mark.django_db
def test_custom_data_starts_empty_and_keeps_what_is_stored():
    event = make_event()
    event.save()

    assert OutboxEvent.objects.get().custom_data == {}
    OutboxEvent.objects.filter(pk=event.pk).update(custom_data={"colour": "red", "sizes": [38, 40]})
    assert OutboxEvent.objects.get().custom_data == {"colour": "red", "sizes": [38, 40]}


@pytest.mark.django_db
def test_a_row_inserted_without_custom_data_gets_the_database_default():
    """Code still on the previous release inserts rows without the column while a deploy migrates."""
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO live_outboxevent (id, scope_kind, scope_key, name, payload, actor, created_at) "
            "VALUES (%s, 'hub', 'a', 'testapp.thing.created', '{}', '', now())",
            [uuid.uuid7()],
        )

    assert OutboxEvent.objects.get().custom_data == {}


@pytest.mark.django_db
def test_the_migrations_of_live_match_its_models():
    call_command("makemigrations", "live", "--check", "--dry-run", verbosity=0)


@pytest.mark.django_db
def test_primary_keys_of_rows_created_in_sequence_are_time_ordered():
    first = make_event()
    first.save()
    second = make_event()
    second.save()

    assert first.pk.int < second.pk.int
    assert list(OutboxEvent.objects.values_list("pk", flat=True)) == [first.pk, second.pk]


@pytest.mark.django_db  # full_clean also checks the primary key is unique
@pytest.mark.parametrize("name", ["bad.name", "testapp.thing.created.extra", "Testapp.thing.created", "testapp..created"])
def test_full_clean_rejects_a_name_that_is_not_app_entity_fact(name):
    with pytest.raises(ValidationError) as info:
        make_event(name=name).full_clean()

    assert "name" in info.value.message_dict


@pytest.mark.django_db
def test_full_clean_accepts_a_three_part_name():
    make_event(name="testapp.thing.line_added").full_clean()


@pytest.mark.django_db
def test_payload_and_actor_are_optional():
    event = make_event()

    event.full_clean()
    assert event.payload == {}
    assert event.actor == ""
    assert event.delivered_at is None
    assert event.created_at is not None


@pytest.mark.django_db
def test_payload_accepts_uuids_and_decimals():
    key = uuid.uuid7()
    make_event(payload={"id": key, "total": Decimal("12.50")}).save()

    assert OutboxEvent.objects.get().payload == {"id": str(key), "total": "12.50"}


def test_meta_declares_the_scope_index_and_ordering():
    meta = OutboxEvent._meta

    assert [index.fields for index in meta.indexes] == [["scope_kind", "scope_key", "created_at"]]
    assert meta.ordering == ["created_at", "id"]
    assert meta.db_table == "live_outboxevent"
