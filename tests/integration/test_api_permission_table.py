"""The routes need the permissions that api-reference.md lists."""

import re

from edb.api.routes import admin, documents, ebot, graph, kv, sql
from edb.auth.models import Permission

MODULES = {
    "/sql": sql, "/docs": documents, "/kv": kv, "/graph": graph, "/admin": admin, "/ebot": ebot
}


def expected(method, path):
    if path.startswith("/admin"):
        return "admin:"
    if path == "/ebot/query":
        return "ebot:query"
    if path in ("/sql/tables", "/sql/execute") and method == "POST":
        return {"/sql/tables": "db:create_table", "/sql/execute": "db:raw_sql"}[path]
    if method == "GET" or re.search(r"/(select|find|traverse)$", path):
        return "db:read"
    if method == "DELETE" and re.fullmatch(r"/(sql/tables|docs)/{\w+}", path):
        return "db:drop_table"  # a whole table or collection, once there is such a route
    return "db:delete" if method == "DELETE" else "db:write"


def permission_of(route):
    for dependency in route.dependant.dependencies:
        for cell in getattr(dependency.call, "__closure__", None) or ():
            if isinstance(cell.cell_contents, Permission):
                return cell.cell_contents.value
    return None


def test_each_route_needs_the_documented_permission(app_client):
    checked = set()
    for prefix, module in MODULES.items():
        for route in module.router.routes:
            path = prefix + route.path
            for method in route.methods:
                permission = permission_of(route)
                assert permission is not None, f"{method} {path}"
                assert permission.startswith(expected(method, path)), f"{method} {path}: {permission}"
                checked.add((method, path.replace(":path}", "}")))
    # Every route the application serves was checked, but for those without a permission.
    served = {
        (method.upper(), path)
        for path, operations in app_client.app.openapi()["paths"].items()
        for method in operations
        if not path.startswith("/auth/") and path != "/health"
    }
    assert checked == served
