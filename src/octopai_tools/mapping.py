"""Turn Octopai items into readable identities and Knowledge Hub IDs. No network calls."""

import hashlib
from typing import Any

HUB_TOOLS = {"SQLS": "SQL Server"}  # other tools have the same name in both systems


def is_column(item: dict[str, Any]) -> bool:
    return "assetName" in item


def _join(*parts: Any) -> str:
    return ".".join(str(p) for p in parts if p)


def _location(item: dict[str, Any]) -> str:
    return _join(item.get("databaseName"), item.get("schemaName"))


def _once(path: Any) -> str:
    text = str(path or "")
    middle = len(text) // 2
    repeated = len(text) % 2 and text[middle] in "./" and text[:middle] == text[middle + 1:]
    return text[:middle] if repeated else text


def name_of(item: dict[str, Any]) -> str:
    return item.get("assetName" if is_column(item) else "objectName") or ""


def kind_of(item: dict[str, Any]) -> str:
    if is_column(item):
        # external tables have each column twice: in the table and in the storage file that feeds it
        return "file_column" if str(item.get("objectType")).lower() == "file" else "column"
    if item.get("toolType") == "ETL":
        return "process"
    kind = str(item.get("objectType") or "").lower()
    return kind if kind not in ("", "none") else "unknown"


def container_of(item: dict[str, Any]) -> str:
    """Where a column lives: its report, or its table."""
    if item.get("toolType") == "REPORT":
        parts = (item.get("containerObjectPath"), item.get("containerObjectName"))
        return "/".join(p for p in parts if p)
    return _join(_location(item) or item.get("containerObjectPath"), item.get("tableName"))


def full_path_of(item: dict[str, Any]) -> str:
    """The path shown to people. Octopai often repeats a location ("sales.sales"); show it once."""
    name = name_of(item)
    if same_text(item.get("databaseName"), item.get("schemaName")):
        item = {**item, "schemaName": ""}
    item = {**item, "folder": _once(item.get("folder")), "containerObjectPath": _once(item.get("containerObjectPath"))}
    if is_column(item):
        if item.get("toolType") == "REPORT":
            return "/".join(p for p in (container_of(item), item.get("layerName"), name) if p)
        return _join(container_of(item), name)
    if item.get("toolType") in ("ETL", "REPORT"):
        return "/".join(p for p in (item.get("folder"), name) if p)
    return _join(_location(item) or item.get("folder"), name)


def is_located_in(item: dict[str, Any], database: str | None, schema: str | None, table: str | None) -> bool:
    """Octopai's own location filters are case-sensitive, and most columns have no database or schema
    value, only a container path. So compare here instead."""
    location = (_location(item) or item.get("containerObjectPath") or item.get("folder") or "").lower()
    return (
        (not schema or f".{location}".endswith(f".{schema.strip().lower()}"))
        and (not database or f".{database.strip().lower()}." in f".{location}.")
        and (not table or same_text(item.get("tableName"), table))
    )


def hub_id(name: str, layer: str, kind: str, tool: str, path: str) -> str:
    """The Knowledge Hub ID. Undocumented formula, so callers must verify what it returns."""
    text = (name + layer + kind + tool + path).upper()
    return hashlib.md5(text.encode("utf-16-le")).hexdigest().upper()


def hub_candidates(item: dict[str, Any]) -> tuple[str, list[str]]:
    """The path the Knowledge Hub object must have, and the IDs to try."""
    name, folder, location = name_of(item), item.get("folder") or "", _location(item)
    tool = HUB_TOOLS.get(item.get("toolName") or "", item.get("toolName") or "")
    kind = str(item.get("objectType") or "").upper()
    if is_column(item):
        if item.get("toolType") == "REPORT":
            return "", []  # the lineage data does not contain a report column's Knowledge Hub path
        path = container_of(item)
        options = [("Physical", "Column", path)]
    elif kind == "REPORT":
        path, options = folder, [("Presentation", "Report", "")]
    elif kind.startswith("SQL_"):
        path = folder.split(".", 1)[-1]  # without the server name
        options = [("Physical", kind, path), ("Physical", kind, folder)]
    elif item.get("toolType") == "ETL":
        path, options = folder, [("Physical", "ETL", folder), ("Physical", "ETL", "")]
    else:
        path = location
        kinds = [kind] if kind in ("TABLE", "VIEW") else ["TABLE", "VIEW"]
        options = [("Physical", k, location) for k in kinds]
    return path, [hub_id(name, layer, k, tool, p) for layer, k, p in options]


def same_text(a: Any, b: Any) -> bool:
    return str(a or "").strip().lower() == str(b or "").strip().lower()
