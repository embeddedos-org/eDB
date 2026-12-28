"""A set given to or returned by RBACManager is not the one it uses."""

from edb.auth.models import ROLE_PERMISSIONS, Permission, Role
from edb.auth.rbac import RBACManager


def test_changing_the_result_does_not_change_a_builtin_role():
    try:
        RBACManager().get_permissions("read_only").add(Permission.DB_WRITE)
        assert RBACManager().can_write("read_only") is False
    finally:
        ROLE_PERMISSIONS[Role.READ_ONLY].discard(Permission.DB_WRITE)


def test_a_custom_role_keeps_its_own_set():
    rbac = RBACManager()
    given = {Permission.DB_READ}
    rbac.create_custom_role("auditor", given)
    given.add(Permission.DB_WRITE)
    rbac.get_permissions("auditor").add(Permission.DB_DELETE)
    assert rbac.get_permissions("auditor") == {Permission.DB_READ}
