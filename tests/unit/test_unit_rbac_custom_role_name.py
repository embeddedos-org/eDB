# SPDX-License-Identifier: MIT
"""create_custom_role() refuses a built-in role's name and copies the permissions.

has_permission() and get_permissions() look a built-in role up first, so a
custom role named "admin" or "read_only" was stored and never used, and the
caller was not told. The permissions set was kept by reference, so changing
the caller's set afterwards changed the role.
"""

import pytest

from edb.auth.models import Permission, Role
from edb.auth.rbac import RBACManager


@pytest.mark.parametrize("name", [r.value for r in Role])
def test_builtin_role_name_is_refused(name: str) -> None:
    rbac = RBACManager()
    before = rbac.get_permissions(name)
    with pytest.raises(ValueError, match="built-in role"):
        rbac.create_custom_role(name, {Permission.DB_READ})
    assert rbac.get_permissions(name) == before


def test_read_only_cannot_be_redefined_to_nothing() -> None:
    rbac = RBACManager()
    with pytest.raises(ValueError):
        rbac.create_custom_role("read_only", set())
    assert rbac.can_read("read_only") is True


def test_later_change_to_the_callers_set_does_not_change_the_role() -> None:
    rbac = RBACManager()
    perms = {Permission.DB_READ}
    rbac.create_custom_role("viewer", perms)
    perms.add(Permission.ADMIN_USERS)
    assert rbac.is_admin("viewer") is False
    assert rbac.get_permissions("viewer") == {Permission.DB_READ}


def test_other_names_still_work() -> None:
    rbac = RBACManager()
    rbac.create_custom_role("auditor", {Permission.DB_READ})
    assert rbac.can_read("auditor") is True
    assert rbac.can_write("auditor") is False
