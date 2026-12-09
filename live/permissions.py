"""The refusal of a permission a person lacks, in the words a business reads beside the switch of its role.

A permission's code (``sale.take_payment``) is never shown to a person: the refusal names it by the phrase its app
declares (``permissions = {code: phrase}``, check E027), and one no app declares is refused without naming it. The code
stays on the error, for the server's own use.
"""

from collections.abc import Mapping

from django.utils.translation import gettext

from live.errors import PermissionDenied
from live.meta import all_live_app_configs


def refusal(permission: str) -> PermissionDenied:
    """The error that refuses whoever lacks ``permission``, in the language active now."""
    phrase = _phrase(permission)
    if phrase is None:
        message = gettext("You don't have permission to do this.")
    else:
        message = gettext("You don't have permission to “%(action)s”.") % {"action": phrase}
    error = PermissionDenied(message)
    error.permission = permission
    return error


def _phrase(permission: str) -> str | None:
    for config in all_live_app_configs():
        if isinstance(config.permissions, Mapping) and permission in config.permissions:
            return str(config.permissions[permission])
    return None
