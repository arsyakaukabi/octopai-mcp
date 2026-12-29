"""The tools as plain Python functions, independent of MCP."""

import threading
import time
from collections import Counter, OrderedDict
from typing import Any, Callable, Literal

from . import mapping
from .client import OctopaiClient, OctopaiError
from .lineage import Direction, LineageGraph, path_to
from .models import (
    AffectedAsset, AffectedReport, Asset, AssetDetails, Connection, Connections, Group, Impact,
    Lineage, Node, SearchResult, Source, Sources,
)

Kind = Literal["table", "view", "column", "report", "process"]
Level = Literal["cross_system", "column"]
Tool = Literal[
    "IMPALA", "HIVE", "SQLS", "FILE", "KAFKA", "TABLEAU", "NIFI", "Dataiku", "Informatica",
    "AtScale", "Cloudera Machine Learning",
]

ASSETS, LINEAGE = "/api/v2.0/assets/query", "/api/v2.0/lineage"
LEVEL_CODES = {"cross_system": 1, "column": 2}
DIRECTION_CODES = {"upstream": 1, "downstream": 2}
STATUS_NAMES = {"1": "Approved", "2": "Pending", "3": "Not for use"}  # from getStatus; 0 means not set
HOUR, LINEAGE_TTL = 3600, 900
GRAPH_LIMIT = 300  # nodes per lineage request, and for get_lineage as a whole
ANALYSIS_LIMIT = 1000  # nodes for impact and source analysis
SCAN_PAGE, SCAN_PAGES = 1000, 5  # name matches checked per search when a location is given
MAX_REQUESTS = 40  # lineage requests per tool call
MAX_SECONDS = 40
MAX_TEXT = 2000

NO_LINEAGE = "No lineage found in Octopai. This does not prove that the asset has no dependencies."
KEY_NOT_FOUND = "Asset key not found. Call search_assets to get a valid key."


class TTLCache:
    def __init__(self, seconds: float, size: int = 500):
        self._seconds, self._size = seconds, size
        self._data: OrderedDict[Any, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Any) -> Any:
        with self._lock:
            stored, value = self._data.get(key, (0.0, None))
            return value if value is not None and time.monotonic() - stored < self._seconds else None

    def set(self, key: Any, value: Any) -> None:
        with self._lock:
            self._data[key] = (time.monotonic(), value)
            self._data.move_to_end(key)
            while len(self._data) > self._size:
                self._data.popitem(last=False)


def _asset_fields(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "asset_key": item["_key"],
        "name": mapping.name_of(item),
        "full_path": mapping.full_path_of(item),
        "kind": mapping.kind_of(item),
        "tool": item.get("toolName") or None,
        "connection": item.get("connLogicName") or None,
    }


def _text(value: Any) -> str | None:
    text = str(value or "").strip()
    return text[:MAX_TEXT] + " [cut]" if len(text) > MAX_TEXT else text or None


class OctopaiService:
    def __init__(self, client: OctopaiClient):
        self._client = client
        self._items = TTLCache(HOUR, 5000)
        self._lookups = TTLCache(HOUR)
        self._lineage_cache = TTLCache(LINEAGE_TTL)

    def _cached(self, cache: TTLCache, key: Any, load: Callable[[], Any]) -> Any:
        value = cache.get(key)
        if value is None:
            value = load()
            cache.set(key, value)
        return value

    # --- search and details ---

    def search_assets(
        self, query: str, asset_kind: Kind | None = None, tool: Tool | None = None,
        database: str | None = None, schema: str | None = None, table: str | None = None,
        limit: int = 20, cursor: str | None = None,
    ) -> SearchResult:
        query = query.strip()
        if not query:
            raise OctopaiError("query is empty. Pass part of the asset name.")
        if table and asset_kind != "column":
            raise OctopaiError('table works only with asset_kind="column".')
        if cursor is not None and not (cursor.isascii() and cursor.isdigit() and len(cursor) < 8):
            raise OctopaiError("Invalid cursor. Use the cursor from the previous page, or leave it out.")
        offset = int(cursor or 0)
        body: dict[str, Any] = {
            "assetType": 2 if asset_kind == "column" else 1,
            "AssetNames": [query],
        }
        if asset_kind in ("table", "view", "report"):
            # this filter is case-sensitive, and AtScale spells its type differently
            body["ObjectType"] = "Table" if (asset_kind, tool) == ("table", "AtScale") else asset_kind.upper()
        elif asset_kind == "process":
            body["ToolTypes"] = ["ETL"]
        if tool:
            body["ToolNames"] = [tool]
        # hasMore from the API is always false, so ask for one extra row
        located = bool(database or schema or table)
        page_size = SCAN_PAGE if located else limit + 1
        rows: list[dict[str, Any]] = []
        next_offset: int | None = offset
        for _ in range(SCAN_PAGES if located else 1):
            page = self._client.request("POST", ASSETS, body | {"limit": page_size, "Offset": next_offset})
            page = page.get("items") or []
            for position, row in enumerate(page, next_offset):
                if mapping.is_located_in(row, database, schema, table):
                    if len(rows) == limit:
                        next_offset = position
                        break
                    rows.append(row)
            else:
                next_offset = next_offset + len(page) if len(page) == page_size else None
                if next_offset is not None:
                    continue
            break
        has_more = next_offset is not None
        for row in rows:
            self._items.set(row["_key"], row)
        rows.sort(key=lambda row: not mapping.same_text(mapping.name_of(row), query))
        note = None
        if has_more and len(rows) < limit:
            note = (f"Only the first {next_offset} name matches were checked against the database, schema and table. "
                    "Use the cursor to check more, or a more specific name.")
        elif not rows and offset:
            note = "No more results."
        elif not rows:
            note = ("No match in Octopai. query matches part of the asset name only: put the schema in schema, "
                    "not in query. Columns are found only with asset_kind=\"column\". Tables in databases that "
                    "Octopai does not scan have kind unknown: leave out asset_kind to find them.")
        return SearchResult(
            assets=[Asset(**_asset_fields(row)) for row in rows],
            has_more=has_more, cursor=str(next_offset) if has_more else None, note=note,
        )

    def _item(self, asset_key: str) -> dict[str, Any]:
        item = self._items.get(asset_key)
        if item:
            return item
        for level in ("cross_system", "column"):
            start = self._lineage(asset_key, level, "downstream", 1, 1).get("startNode")
            if start:
                self._items.set(asset_key, start)
                return start
        raise OctopaiError(KEY_NOT_FOUND)

    def get_asset(self, asset_key: str) -> AssetDetails:
        item = self._item(asset_key)
        details = AssetDetails(
            **_asset_fields(item),
            data_type=_text(item.get("dataType")),
            direct_inputs=item.get("ins"), direct_outputs=item.get("outs"),
            is_faked=item.get("isFaked"), updated=item.get("updatedDate") or None,
            details_found=False,
        )
        try:
            found = self._cached(self._lookups, ("hub", asset_key), lambda: self._hub_details(item))
        except OctopaiError as exc:
            if exc.status in (401, 403):
                raise
            details.note = f"The description lookup failed, so these fields are unknown: {exc}"
            return details
        if not found:
            details.note = ("No Knowledge Hub entry with this exact name and path was found, "
                            "so description, owner, steward and status are unknown.")
            return details
        details.details_found = True
        details.data_type = details.data_type or _text(found.get("dATA_TYPE"))
        details.description = next(filter(None, map(_text, (
            found.get("oBJECT_DESCRIPTION"), found.get("oCT_OBJECT_DESCRIPTION"),
            found.get("oCT_SHORT_DESCRIPTION")))), None)
        details.calculation_description = _text(found.get("oCT_CALCULATION_DESCRIPTION"))
        if not mapping.same_text(found.get("eXPRESSION"), found.get("oBJECT_PATH")):  # tables repeat their path here
            details.expression = _text(found.get("eXPRESSION"))
        details.owner = _text(found.get("oWNER"))
        details.steward = _text(found.get("dATA_STEWARD"))
        code = str(found.get("aBG_STATUS") or "0")
        details.status = None if code == "0" else STATUS_NAMES.get(code, f"unknown code {code}")
        return details

    def _hub_details(self, item: dict[str, Any]) -> dict[str, Any]:
        path, ids = mapping.hub_candidates(item)
        for object_id in ids:
            data = self._client.graphql("object_details", object_id=object_id, user_id="")
            for row in (data.get("oBG") or {}).get("getObjectDetails") or []:
                # The ID formula is undocumented and reports can share an ID: accept only an exact match.
                if mapping.same_text(row.get("oBJECT_NAME"), mapping.name_of(item)) and mapping.same_text(
                    row.get("oBJECT_PATH"), path
                ):
                    return row
        return {}

    def list_connections(self) -> Connections:
        rows = self._cached(self._lookups, "connections", self._client.connections)
        return Connections(connections=[
            Connection(id=str(r["CONNECTION_ID"]), name=r["CONNECTION_NAME"],
                       tool=r["MODULE_NAME"], type=r["MODULE_TYPE"]) for r in rows
        ])

    # --- lineage ---

    def _lineage_key(self, asset_key: str, level: Level, direction: Direction, depth: int, limit: int) -> tuple:
        return (asset_key, level, direction, depth, limit)

    def _lineage(self, asset_key: str, level: Level, direction: Direction, depth: int, limit: int) -> dict:
        return self._cached(
            self._lineage_cache, self._lineage_key(asset_key, level, direction, depth, limit),
            lambda: self._client.request("POST", LINEAGE, {
                "assetKey": asset_key, "assetType": LEVEL_CODES[level], "depth": depth,
                "limit": limit, "direction": DIRECTION_CODES[direction],
            }),
        )

    def _graph(
        self, asset_key: str, level: Level, direction: Direction, depth: int, max_nodes: int
    ) -> tuple[LineageGraph, dict[str, int], dict[str, str], list[str]]:
        """Collect lineage. Octopai stops early at some ETL jobs, so ask again from those nodes."""
        started, requests = time.monotonic(), 1
        first = self._lineage(asset_key, level, direction, depth, GRAPH_LIMIT)
        start = first.get("startNode")
        if not start:
            other: Level = "column" if level == "cross_system" else "cross_system"
            if self._lineage(asset_key, other, direction, 1, 1).get("startNode"):
                raise OctopaiError(f'This asset has no {level} lineage. Call again with level="{other}".')
            raise OctopaiError(KEY_NOT_FOUND)
        self._items.set(asset_key, start)
        graph, reasons, asked = LineageGraph(start, direction), [], {asset_key}
        graph.add(first)
        while True:
            distance, parent = graph.walk(depth)
            if len(distance) - 1 > max_nodes:
                reasons.append(f"The limit of {max_nodes} assets was reached.")
                break
            open_nodes = [k for k, d in distance.items() if d < depth and graph.has_missing_links(k)]
            todo = [k for k in open_nodes if k not in asked]
            if not todo:
                if open_nodes:
                    reasons.append(f"Octopai reports more links on {len(open_nodes)} assets than it returned.")
                break
            key = todo[0]
            arguments = (key, level, direction, depth - distance[key], GRAPH_LIMIT)
            if self._lineage_cache.get(self._lineage_key(*arguments)) is None:
                if requests >= MAX_REQUESTS or time.monotonic() - started > MAX_SECONDS:
                    reasons.append(f"The request limit was reached with {len(todo)} assets not followed. "
                                   "Call again with the same arguments within 15 minutes to continue.")
                    break
                requests += 1
            asked.add(key)
            graph.add(self._lineage(*arguments))
        if any(d == depth and graph.has_missing_links(k) for k, d in distance.items()):
            reasons.append(f"The depth limit of {depth} hops was reached and more assets follow.")
        kept = set(list(distance)[: max_nodes + 1])
        return graph, {k: d for k, d in distance.items() if k in kept}, parent, reasons

    @staticmethod
    def _notes(empty: bool, *extra: str | None) -> str | None:
        return " ".join(filter(None, (NO_LINEAGE if empty else None, *extra))) or None

    def get_lineage(
        self, asset_key: str, direction: Direction, level: Level = "cross_system",
        depth: int = 2, max_nodes: int = 50,
    ) -> Lineage:
        graph, distance, _, reasons = self._graph(asset_key, level, direction, depth, max_nodes)
        ids = {key: number for number, key in enumerate(distance, 1)}
        return Lineage(
            nodes=[
                Node(id=ids[key], asset_key=key, full_path=mapping.full_path_of(graph.nodes[key]),
                     kind=mapping.kind_of(graph.nodes[key]), tool=graph.nodes[key].get("toolName") or None, hops=hops)
                for key, hops in distance.items()
            ],
            edges=sorted((ids[a], ids[b]) for a, b in graph.edges_between(set(distance))),
            truncated=bool(reasons), truncation_reasons=reasons, note=self._notes(len(distance) == 1),
        )

    def analyze_impact(
        self, asset_key: str, level: Level = "cross_system", depth: int = 5, max_items: int = 20
    ) -> Impact:
        graph, distance, parent, reasons = self._graph(asset_key, level, "downstream", depth, ANALYSIS_LIMIT)
        affected = [key for key in distance if key != graph.start]
        paths = {key: mapping.full_path_of(graph.nodes[key]) for key in distance}
        groups = Counter(
            (mapping.kind_of(graph.nodes[k]), graph.nodes[k].get("toolName") or None) for k in affected
        )
        reports: dict[str, str] = {}  # report name and path -> nearest asset; report columns share one report
        others = []
        for key in affected:
            node = graph.nodes[key]
            if node.get("toolType") == "REPORT":
                reports.setdefault(mapping.container_of(node) if mapping.is_column(node) else paths[key], key)
            else:
                others.append(key)
        hint = None
        if not reports:
            hint = ("No report found, but a report may still use this asset. Reports that read from "
                    "databases that Octopai does not scan are not linked to scanned tables.")
            if level == "column":
                hint += (" Column links to reports are rare. Also run analyze_impact with level=\"cross_system\" "
                         "on the table that has this column.")
        return Impact(
            affected_count=len(affected),
            affected_by_kind=[Group(kind=k, tool=t, count=n) for (k, t), n in groups.most_common()],
            report_count=len(reports),
            reports=[
                AffectedReport(asset_key=key, report=report, hops=distance[key],
                               path=[paths[k] for k in path_to(key, parent)])
                for report, key in list(reports.items())[:max_items]
            ],
            other_assets=[
                AffectedAsset(asset_key=k, full_path=paths[k], kind=mapping.kind_of(graph.nodes[k]), hops=distance[k])
                for k in others[:max_items]
            ],
            omitted_from_lists=max(0, len(reports) - max_items) + max(0, len(others) - max_items),
            truncated=bool(reasons), truncation_reasons=reasons,
            note=self._notes(not affected, "All counts are minimums." if reasons else None, hint),
        )

    def trace_sources(
        self, asset_key: str, level: Level = "cross_system", depth: int = 5, max_items: int = 20
    ) -> Sources:
        graph, distance, parent, reasons = self._graph(asset_key, level, "upstream", depth, ANALYSIS_LIMIT)
        upstream = [key for key in distance if key != graph.start]
        ends = [k for k in upstream if not any(n in distance for n in graph.next_of(k))]
        paths = {key: mapping.full_path_of(graph.nodes[key]) for key in distance}
        circular = "Every upstream asset also has an input in this graph: the lineage is circular."
        return Sources(
            upstream_count=len(upstream),
            source_count=len(ends),
            sources=[
                Source(asset_key=k, full_path=paths[k], kind=mapping.kind_of(graph.nodes[k]),
                       tool=graph.nodes[k].get("toolName") or None, hops=distance[k],
                       has_unseen_inputs=graph.has_missing_links(k),
                       path=[paths[p] for p in reversed(path_to(k, parent))])
                for k in ends[:max_items]
            ],
            omitted_from_lists=max(0, len(ends) - max_items),
            truncated=bool(reasons), truncation_reasons=reasons,
            note=self._notes(not upstream, circular if upstream and not ends else None,
                             "All counts are minimums." if reasons else None),
        )
