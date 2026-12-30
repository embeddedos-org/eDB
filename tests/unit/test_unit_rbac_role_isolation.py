# SPDX-License-Identifier: MIT
"""Role-name resolution and custom-role isolation in edb/auth/rbac.py.

tests/unit/test_unit_rbac.py pins the built-in matrix and one custom
role. This file covers what it leaves open: role names are matched
exactly (case and surrounding spaces), custom roles belong to one
RBACManager and never widen a built-in role, re-creating a custom role
replaces its permissions, the convenience checks follow a custom role's
permissions, and the denial message names a custom role.
"""

import pytest

from edb.auth.models import Permission, Role
from edb.auth.rbac import PermissionDeniedError, RBACManager


@pytest.fixture
def rbac() -> RBACManager:
    return RBACManager()


class TestRoleNameMatching:
    @pytest.mark.parametrize("name", ["ADMIN", "Admin", " admin", "admin ", "admin\n"])
    def test_near_miss_spellings_of_admin_get_nothing(self, rbac, name):
        assert rbac.get_permissions(name) == set()
        assert rbac.is_admin(name) is False
        assert rbac.can_read(name) is False

    @pytest.mark.parametrize("role", list(Role))
    def test_enum_and_its_string_value_answer_alike_for_every_permission(self, rbac, role):
        for permission in Permission:
            assert rbac.has_permission(role, permission) == rbac.has_permission(
                role.value, permission
            ), (role, permission)


class TestCustomRoleIsolation:
    def test_custom_role_is_local_to_its_manager(self, rbac):
        rbac.create_custom_role("auditor", {Permission.ADMIN_AUDIT})
        other = RBACManager()
        assert rbac.has_permission("auditor", Permission.ADMIN_AUDIT) is True
        assert other.has_permission("auditor", Permission.ADMIN_AUDIT) is False
        assert other.get_permissions("auditor") == set()

    def test_custom_role_does_not_widen_a_builtin_role(self, rbac):
        rbac.create_custom_role("superuser", set(Permission))
        assert rbac.has_permission(Role.READ_ONLY, Permission.ADMIN_USERS) is False
        assert rbac.has_permission(Role.READ_WRITE, Permission.DB_RAW_SQL) is False

    def test_recreating_a_custom_role_replaces_its_permissions(self, rbac):
        rbac.create_custom_role("ops", {Permission.DB_READ, Permission.DB_WRITE})
        rbac.create_custom_role("ops", {Permission.DB_DELETE})
        assert rbac.get_permissions("ops") == {Permission.DB_DELETE}
        assert rbac.can_read("ops") is False
        assert rbac.can_write("ops") is False

    def test_non_ascii_custom_role_name(self, rbac):
        rbac.create_custom_role("lecteur-é", {Permission.DB_READ})
        assert rbac.can_read("lecteur-é") is True
        assert rbac.can_read("lecteur-e") is False


class TestConvenienceChecksOnCustomRoles:
    def test_checks_follow_the_custom_permissions(self, rbac):
        rbac.create_custom_role("janitor", {Permission.DB_DELETE})
        assert rbac.can_delete("janitor") is True
        assert rbac.can_read("janitor") is False
        assert rbac.can_write("janitor") is False

    def test_is_admin_needs_admin_users_not_other_admin_permissions(self, rbac):
        rbac.create_custom_role("role-admin", {Permission.ADMIN_ROLES, Permission.ADMIN_AUDIT})
        rbac.create_custom_role("user-admin", {Permission.ADMIN_USERS})
        assert rbac.is_admin("role-admin") is False
        assert rbac.is_admin("user-admin") is True


class TestCheckPermissionOnCustomRoles:
    def test_empty_custom_role_is_denied_with_its_name_in_the_message(self, rbac):
        rbac.create_custom_role("nobody", set())
        with pytest.raises(PermissionDeniedError) as excinfo:
            rbac.check_permission("nobody", Permission.DB_READ)
        message = str(excinfo.value)
        assert "'nobody'" in message
        assert "'db:read'" in message

    def test_granted_custom_permission_passes_check(self, rbac):
        rbac.create_custom_role("writer2", {Permission.DB_WRITE})
        rbac.check_permission("writer2", Permission.DB_WRITE)
        with pytest.raises(PermissionDeniedError):
            rbac.check_permission("writer2", Permission.DB_DROP_TABLE)
