"""What a turn offers when it publishes a thing on the web or takes it off: a menu on the menus' public page, or the
website. Taking a thing off the web unpublishes it; the thing stays (ERPlora/live#221)."""

import pytest

from live import assistant
from tests.assistant_catalogue import NOISE, tool


#: The Hub's menus and website, with their real descriptions: the writes that publish and unpublish beside the ones
#: that withdraw a menu, take it off the till or change it, and their reads.
PUBLISHED = [
    tool("combo.combo.create", "Create a menu or combo at a closed price («menu of the day at 13.50 eaten in, VAT "
         "restaurant.food»)."),
    tool("combo.combo.delete", "Withdraw a menu for good, with its courses and choices. Tickets already issued keep "
         "their copy. To stop selling it for a while, set it off sale instead."),
    tool("combo.combo.get", "One menu with its courses and the choices of each, whether it is published online and the "
         "address of the menus' public page. Name it by id or by name («menu of the day»).", "query"),
    tool("combo.combo.list", "List the menus and combos with their closed price and whether they are on sale.",
         "query"),
    tool("combo.combo.publish", "Show a menu on the business's public page of menus, named by its id or its name: "
         "anyone opens that page from their phone and sees it. To take it off, combo.combo.unpublish."),
    tool("combo.combo.set_active", "Put a menu on sale or take it off the till for now, named by its id or its name: "
         "it stays on the list of menus and nothing else of it changes."),
    tool("combo.combo.unpublish", "Take a menu off the business's public page of menus, named by its id or its name: "
         "it stays on the list of menus and on sale. To show it again, combo.combo.publish."),
    tool("combo.combo.update", "Change a menu: name, closed price, how it is sold. To show it online or take it off, "
         "combo.combo.publish and combo.combo.unpublish."),
    tool("combo.group.delete", "Remove a course from its menu, with its choices."),
    tool("combo.option.delete", "Remove a choice from its course."),
    tool("website.site.get", "The business's website: its template and the content of each section, which version is "
         "published and whether it is online.", "query"),
    tool("website.site.publish", "Publishes the website's draft: from now on, whoever opens the business's address "
         "sees it."),
    tool("website.site.save", "Saves the website's whole draft: its template, its theme and each section."),
    tool("website.site.unpublish", "Takes the website offline: the business's address goes back to the team's sign-in "
         "page until it is published again. Nothing is lost."),
    *NOISE,
]
APPS = {"combo": "menús y combos menus combos", "website": "página web website"}


def published_apps(label: str, language: str) -> frozenset[str]:
    return frozenset(assistant.stems(APPS.get(label, label)))


def offered(*texts: str, language: str = "es") -> list[str]:
    tools = {op.name: op for op in PUBLISHED}
    return [op.name for op in assistant.relevant(tools, list(texts), language, app_words=published_apps)]


@pytest.mark.parametrize(
    ("said", "actions"),
    [
        ("publica el menú del día en la web", {"publish"}),
        ("hay que publicar el menú infantil", {"publish"}),
        ("publícalo en internet", {"publish"}),
        ("publish the kids' menu on the web", {"publish"}),
        ("despublica el menú del día", {"unpublish"}),
        ("hay que despublicar el menú infantil", {"unpublish"}),
        ("despublícalo", {"unpublish"}),
        ("unpublish the kids' menu", {"unpublish"}),
        ("quita de la web el menú del día", {"unpublish"}),
        ("quita de internet el menú del día", {"unpublish"}),
        ("quita el menú del día de la web", {"unpublish"}),
        ("quita el menú del día de internet", {"unpublish"}),
        ("quítalo de la web", {"unpublish"}),
        ("hay que quitar el menú infantil de la web", {"unpublish"}),
        ("retira el menú infantil de internet", {"unpublish"}),
        ("take the menu of the day off the web", {"unpublish"}),
        ("take the kids' menu off the internet", {"unpublish"}),
    ],
)
def test_publishing_and_taking_off_the_web_ask_for_their_action(said, actions):
    """«Publica» and «publish» ask to publish, and «despublica» and «unpublish» to unpublish, in the infinitive and with
    their pronouns. Taking a thing off the web or the internet («quita… de la web», «take… off the internet»),
    with the thing said before or after where it is taken off, unpublishes it and deletes nothing: what goes is its
    place on the web, as «quita el vino de la cesta» does not delete the wine."""
    assert assistant.asked([said]).verbs == actions


@pytest.mark.parametrize(
    "said",
    ["quita el menú del día", "retira el menú infantil", "quita el vino de la cesta", "take the kids' menu off the till"],
)
def test_taking_away_anything_but_from_the_web_unpublishes_nothing(said):
    """What is taken away from anywhere but the web is what it was: withdrawn, taken out or off the till."""
    assert "unpublish" not in assistant.asked([said]).verbs


@pytest.mark.parametrize(
    "said",
    ["dame la dirección de la página pública de los menús", "¿la web es pública?", "cambia la foto de la web pública"],
)
def test_public_said_of_a_thing_publishes_nothing(said):
    """«Pública» is also what a page is: written without its accent it is «publica», which asks to publish only where a
    command starts."""
    assert "publish" not in assistant.asked([said]).verbs


@pytest.mark.parametrize(
    ("said", "language", "first"),
    [
        ("quita el menú del día de la web", "es", "combo.combo.unpublish"),
        ("quita de la web el menú del día", "es", "combo.combo.unpublish"),
        ("quita de internet el menú del día", "es", "combo.combo.unpublish"),
        ("despublica el menú del día", "es", "combo.combo.unpublish"),
        ("publica el menú del día en la web", "es", "combo.combo.publish"),
        ("publica el menú del día", "es", "combo.combo.publish"),
        ("take the menu of the day off the web", "en", "combo.combo.unpublish"),
        ("unpublish the menu of the day", "en", "combo.combo.unpublish"),
        ("publish the menu of the day", "en", "combo.combo.publish"),
        ("despublica la web", "es", "website.site.unpublish"),
        ("publica la página web", "es", "website.site.publish"),
        ("unpublish the website", "en", "website.site.unpublish"),
    ],
)
def test_the_write_that_publishes_or_unpublishes_the_thing_named_comes_first(said, language, first):
    """Before, «quita el menú del día de la web» offered withdrawing the menu first and its unpublishing not at all, and
    «despublica» and «unpublish» offered publishing before unpublishing."""
    names = offered(said, language=language)
    assert names[0] == first, names[:5]


def test_taking_it_off_the_web_after_naming_the_menu_unpublishes_the_menu():
    """«Quítalo de la web», said after the menu was named in the turn, unpublishes that menu and withdraws nothing."""
    names = offered("¿está publicado el menú del día?", "quítalo de la web")
    assert names[0] == "combo.combo.unpublish", names[:5]
    assert names.index("combo.combo.unpublish") < names.index("combo.combo.delete")


def test_withdrawing_the_menu_still_withdraws_it():
    names = offered("quita el menú del día")
    assert names[0] == "combo.combo.delete", names[:5]
