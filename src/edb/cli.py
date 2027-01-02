"""eDB CLI entry point.

Provides commands: serve, init, shell, backup, restore, check, admin, version
"""

from __future__ import annotations

import argparse
import getpass


def main() -> None:
    parser = argparse.ArgumentParser(prog="edb", description="eDB: Unified Multi-Model Database")
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    serve_p = subparsers.add_parser("serve", help="Start the eDB API server")
    # No defaults here: an omitted flag falls back to EDB_API_HOST, EDB_API_PORT
    # and EDB_DB_PATH (environment or .env), then to the EDBConfig defaults.
    serve_p.add_argument("--host", default=None, help="Default: EDB_API_HOST or 127.0.0.1")
    serve_p.add_argument("--port", type=int, default=None, help="Default: EDB_API_PORT or 8000")
    serve_p.add_argument("--reload", action="store_true")
    serve_p.add_argument("--db", default=None, help="Default: EDB_DB_PATH or edb_data.db")

    init_p = subparsers.add_parser("init", help="Initialize a new eDB database")
    init_p.add_argument("--db", default="edb_data.db")

    shell_p = subparsers.add_parser("shell", help="Open interactive SQL shell")
    shell_p.add_argument("--db", default="edb_data.db")

    backup_p = subparsers.add_parser("backup", help="Backup the database")
    backup_p.add_argument("--db", default="edb_data.db")
    backup_p.add_argument("--dest", required=True, help="Backup destination path")

    restore_p = subparsers.add_parser("restore", help="Restore database from backup")
    restore_p.add_argument(
        "--source",
        required=True,
        help=(
            "Backup file to restore from, as made by `edb backup`. A copy of a database "
            "file taken while eDB had it open can miss writes still in its -wal."
        ),
    )
    restore_p.add_argument("--db", default="edb_data.db", help="Target database path")

    check_p = subparsers.add_parser(
        "check",
        help="Report views and triggers that reach eDB's internal tables",
        description=(
            "List every view and trigger that reads or writes one of eDB's internal tables "
            "(a name starting with _ or sqlite_), or that cannot be checked. Exits 1 if "
            "there is any, 0 if not. "
            "The database is opened read-only and nothing is changed."
        ),
    )
    check_p.add_argument("--db", default="edb_data.db")

    admin_p = subparsers.add_parser("admin", help="Admin user management")
    admin_sub = admin_p.add_subparsers(dest="admin_command", help="Admin commands")
    admin_create_p = admin_sub.add_parser("create", help="Create an admin user")
    admin_create_p.add_argument("--username", required=True, help="Admin username")
    admin_create_p.add_argument("--password", default=None, help="Admin password (prompted if omitted)")
    admin_create_p.add_argument("--db", default="edb_data.db")

    subparsers.add_parser("version", help="Show eDB version")

    args = parser.parse_args()

    if args.command == "serve":
        _cmd_serve(args)
    elif args.command == "init":
        _cmd_init(args)
    elif args.command == "shell":
        _cmd_shell(args)
    elif args.command == "backup":
        _cmd_backup(args)
    elif args.command == "restore":
        _cmd_restore(args)
    elif args.command == "check":
        _cmd_check(args)
    elif args.command == "admin":
        if args.admin_command == "create":
            _cmd_admin_create(args)
        else:
            admin_p.print_help()
    elif args.command == "version":
        _cmd_version()
    else:
        parser.print_help()


def _cmd_serve(args: argparse.Namespace) -> None:
    import os

    from edb.config import EDBConfig

    # A flag on the command line wins; otherwise use what the app itself would
    # read (EDB_* environment variables, then .env, then the defaults). The
    # secrets are passed in only so that this lookup does not generate and log
    # throwaway ones; the server loads its own configuration.
    config = EDBConfig(jwt_secret="unused", encryption_key="unused")
    host = args.host if args.host is not None else config.api_host
    port = args.port if args.port is not None else config.api_port
    db_path = args.db if args.db is not None else config.db_path

    # create_app() builds its EDBConfig from the environment, so pass the
    # resolved values on; an exported EDB_DB_PATH must not override --db.
    os.environ["EDB_DB_PATH"] = db_path
    os.environ["EDB_API_HOST"] = host
    os.environ["EDB_API_PORT"] = str(port)

    import uvicorn

    print(f"🚀 Starting eDB API server on {host}:{port}")
    print(f"📁 Database: {db_path}")
    print(f"📖 API docs: http://{host}:{port}/docs")
    uvicorn.run(
        "edb.api.app:create_app",
        host=host,
        port=port,
        # --reload turns it on; so does EDB_API_RELOAD=true, read like the
        # other settings above (eDB#383).
        reload=args.reload or config.api_reload,
        factory=True,
    )


def _cmd_init(args: argparse.Namespace) -> None:
    from edb.core.database import Database
    from edb.security.audit import AuditLogger

    print(f"📦 Initializing eDB database at: {args.db}")
    db = Database(args.db)
    AuditLogger(db.engine)
    db.close()
    print("✅ Database initialized successfully")
    print("   Run 'edb admin create --username <name>' to create an admin user.")


def _cmd_admin_create(args: argparse.Namespace) -> None:
    from edb.auth.users import UserManager, validate_password_strength
    from edb.core.database import Database

    password = args.password
    if password is None:
        password = getpass.getpass("Enter admin password: ")
        password_confirm = getpass.getpass("Confirm admin password: ")
        if password != password_confirm:
            print("❌ Passwords do not match.")
            return

    try:
        validate_password_strength(password)
    except ValueError as e:
        print(f"❌ {e}")
        return

    db = Database(args.db)
    try:
        um = UserManager(db.engine)
        if um.ensure_admin_exists(username=args.username, password=password):
            print(f"✅ Admin user '{args.username}' created successfully.")
        else:
            print(f"❌ An admin user already exists; '{args.username}' was not created.")
    except ValueError as e:
        print(f"❌ {e}")
    finally:
        db.close()


def _cmd_shell(args: argparse.Namespace) -> None:
    from edb.core.database import Database

    db = Database(args.db)
    print(f"🔗 Connected to: {args.db}")
    print("   Type SQL or 'exit'. Use '.tables', '.collections', '.graph'")
    print()

    try:
        while True:
            try:
                query = input("edb> ").strip()
            except EOFError:
                break

            if not query:
                continue
            if query.lower() in ("exit", "quit", "\\q"):
                break
            if query == ".tables":
                for t in db.sql.list_tables():
                    print(f"  {t}")
                continue
            if query == ".collections":
                for c in db.docs.list_collections():
                    print(f"  {c}")
                continue
            if query == ".graph":
                print(f"  Nodes: {db.graph.node_count()}, Edges: {db.graph.edge_count()}")
                continue

            try:
                result = db.sql.execute_raw(query)
                # A statement that returns rows has columns even when no row
                # matched, so print the header and "(0 rows)" for it.
                if result.rows or result.columns:
                    if result.columns:
                        print("  " + " | ".join(result.columns))
                        print("  " + "-+-".join("-" * max(len(c), 8) for c in result.columns))
                    for row in result.rows:
                        print("  " + " | ".join(str(v) for v in row.values()))
                    print(f"  ({result.row_count} rows)")
                else:
                    # sqlite3 reports rowcount -1 for DDL such as CREATE TABLE.
                    print(f"  OK (affected: {max(result.affected_rows, 0)})")
            except Exception as e:
                print(f"  Error: {e}")
    except KeyboardInterrupt:
        pass
    finally:
        db.close()
        print("\n👋 Bye!")


def _cmd_backup(args: argparse.Namespace) -> None:
    import os

    from edb.core.database import Database

    # Database() creates a missing file, so a mistyped --db would otherwise
    # leave a new empty database there and "back up" that instead.
    if not os.path.isfile(args.db):
        print(f"❌ No database at {args.db}; nothing was backed up.")
        raise SystemExit(1)

    db = Database(args.db)
    db.engine.backup(args.dest)
    db.close()
    print(f"✅ Backup created: {args.dest}")


def _cmd_restore(args: argparse.Namespace) -> None:
    import os
    import shutil
    import stat
    import tempfile

    from edb.core.engine import StorageEngine

    # As in _cmd_backup(): a mistyped path must not end in a traceback.
    if not os.path.isfile(args.source):
        print(f"❌ No backup at {args.source}; nothing was restored.")
        raise SystemExit(1)
    # Restoring a database onto itself would copy only its main file and then
    # delete its -wal, losing the writes still in it.
    if os.path.exists(args.db) and os.path.samefile(args.source, args.db):
        print(f"❌ {args.source} is the database itself; nothing was restored.")
        raise SystemExit(1)
    # Only the main file is copied, so writes in a -wal beside the source would be
    # lost. A copy taken while eDB had the database open with no -wal beside it
    # cannot be told apart from a complete backup; `edb backup` avoids both.
    # Resolved, like the samefile() check above, so a symlink to a live database
    # finds the -wal beside the real file, not beside the link.
    source_wal = os.path.realpath(args.source) + "-wal"
    if os.path.isfile(source_wal) and os.path.getsize(source_wal) > 0:
        print(
            f"❌ {args.source} has writes in {source_wal} that a restore would lose; "
            "nothing was restored. Open and close it with eDB first, or make the "
            "backup with `edb backup`."
        )
        raise SystemExit(1)
    # Copy to a temporary file next to the target first: if the copy fails, the old
    # database (including writes still in its -wal) is left untouched. The copy is
    # checked before it replaces anything, so a file that is not an eDB database (a
    # wrong path, a truncated download) cannot destroy the current one (eDB#314).
    # Each run gets its own temporary file, so two restores cannot swap copies.
    target_dir = os.path.dirname(os.path.abspath(args.db))
    try:
        fd, tmp_path = tempfile.mkstemp(
            prefix=os.path.basename(args.db) + ".", suffix=".restore-tmp", dir=target_dir
        )
    except OSError as e:
        print(f"❌ Could not write next to {args.db} ({e.strerror}); nothing was restored.")
        raise SystemExit(1) from None
    os.close(fd)
    try:
        try:
            shutil.copy2(args.source, tmp_path)
        except OSError as e:
            print(f"❌ Could not read {args.source} ({e.strerror}); nothing was restored.")
            raise SystemExit(1) from None
        problem = StorageEngine.backup_problem(tmp_path)
        if problem is not None:
            print(f"❌ {args.source} is not a usable eDB backup ({problem}); nothing was restored.")
            raise SystemExit(1)
        # copy2() also copies the backup's mode, and a backup is often kept
        # read-only: the restored database could then not be written to. Keep the
        # mode of the database being replaced; a new one gets the backup's mode,
        # with write access for its owner.
        if os.path.exists(args.db):
            replaced = os.stat(args.db)
            mode = replaced.st_mode
            if hasattr(os, "chown"):
                # The group's access is meant for the database's group. If the
                # copy cannot be given that group, its own group gets no access.
                try:
                    os.chown(tmp_path, -1, replaced.st_gid)
                except OSError:
                    mode &= ~stat.S_IRWXG
        else:
            mode = os.stat(tmp_path).st_mode | stat.S_IWUSR
        os.chmod(tmp_path, stat.S_IMODE(mode))
        os.replace(tmp_path, args.db)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    # A -wal/-shm left by the old database would be replayed on top of the restored
    # file the next time it is opened, so remove them only now that it is in place.
    for suffix in ("-wal", "-shm"):
        if os.path.exists(args.db + suffix):
            os.remove(args.db + suffix)
    print(f"✅ Database restored from {args.source} to {args.db}")


def _cmd_check(args: argparse.Namespace) -> None:
    import os
    import sqlite3
    from urllib.request import pathname2url

    from edb.core.schema_check import find_internal_reach

    # As in _cmd_backup(): opening a missing file would create an empty one.
    if not os.path.isfile(args.db):
        print(f"❌ No database at {args.db}; nothing was checked.")
        raise SystemExit(2)
    # Read-only, so the check cannot change the file it reports on (eDB#334).
    uri = "file:" + pathname2url(os.path.abspath(args.db)) + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
        try:
            found = find_internal_reach(conn)
        finally:
            conn.close()
    except sqlite3.Error as e:
        print(f"❌ Could not check {args.db}: {e}")
        raise SystemExit(2) from None
    if not found:
        print(f"✅ No view or trigger in {args.db} reaches eDB's internal tables.")
        return
    # repr(), so a name holding a newline or a terminal control character is
    # printed escaped and cannot fake or rewrite a line of this report.
    reaching = [item for item in found if item.unchecked is None]
    unchecked = [item for item in found if item.unchecked is not None]
    for item in reaching:
        tables = ", ".join(repr(table) for table in item.tables)
        print(f"⚠️  {item.kind} {item.name!r} reaches {tables}")
    for item in unchecked:
        print(f"⚠️  {item.kind} {item.name!r} could not be checked: {item.unchecked!r}")
    if reaching:
        print(
            f"❌ {len(reaching)} view(s) or trigger(s) reach eDB's internal tables. A view can "
            "show their rows (password hashes included) to anyone who may read it, and a "
            "trigger runs on every write to its table. Drop any you did not create on purpose."
        )
    if unchecked:
        # Not "nothing found": an object SQLite cannot prepare today can reach
        # an internal table once a table it names exists (eDB#369 review).
        print(
            f"❌ {len(unchecked)} view(s) or trigger(s) could not be checked, so what they reach "
            "is unknown. Fix or drop them, then run the check again."
        )
    raise SystemExit(1)


def _cmd_version() -> None:
    from edb import __version__

    print(f"eDB v{__version__}")


if __name__ == "__main__":
    main()

