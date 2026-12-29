import pytest
from fakes import FakeClient, column, item, key

from octopai_tools import mapping, service as service_module
from octopai_tools.client import OctopaiError
from octopai_tools.lineage import LineageGraph
from octopai_tools.service import OctopaiService


def report(name, **extra):
    return item(name, "TABLEAU", "REPORT", "REPORT", "Finance/Demo", **extra)


def job(name):
    return item(name, "NIFI", "ETL", "job", "jobs")


def chain(*names, **options):
    return OctopaiService(FakeClient([item(n) for n in names], list(zip(names, names[1:])), **options))


# --- search ---

def test_paging_ends_and_has_no_duplicates():
    service = OctopaiService(FakeClient([item(f"sales_{n}") for n in range(7)]))
    keys, cursor, pages = [], None, 0
    while True:
        page = service.search_assets("sales", limit=3, cursor=cursor)
        keys += [a.asset_key for a in page.assets]
        pages, cursor = pages + 1, page.cursor
        if not page.has_more:
            break
    assert pages == 3 and cursor is None and len(keys) == len(set(keys)) == 7


def test_full_last_page_has_no_next_page():
    page = OctopaiService(FakeClient([item(f"sales_{n}") for n in range(3)])).search_assets("sales", limit=3)
    assert len(page.assets) == 3 and not page.has_more and page.cursor is None


def test_exact_names_first_and_same_name_in_two_schemas_is_told_apart():
    items = [item("sales_old"), item("sales", _key=key("a")), item("Sales", schema="north", folder="north", _key=key("b"))]
    page = OctopaiService(FakeClient(items)).search_assets("sales")
    assert [a.full_path for a in page.assets] == ["demo.sales", "north.Sales", "demo.sales_old"]


@pytest.mark.parametrize("arguments,expected", [
    (dict(asset_kind="table"), {"assetType": 1, "ObjectType": "TABLE"}),
    (dict(asset_kind="table", tool="AtScale"), {"ObjectType": "Table", "ToolNames": ["AtScale"]}),
    (dict(asset_kind="process"), {"assetType": 1, "ToolTypes": ["ETL"]}),
    (dict(asset_kind="column"), {"assetType": 2, "limit": 21, "Offset": 0}),
])
def test_filters_are_sent(arguments, expected):
    client = FakeClient()
    OctopaiService(client).search_assets("x", **arguments)
    assert expected.items() <= client.calls[0].items()


@pytest.mark.parametrize("arguments", [
    dict(query="  "), dict(query="x", cursor="-1"), dict(query="x", cursor="abc"), dict(query="x", cursor="²"),
    dict(query="x", table="t"),
])
def test_bad_search_input_is_rejected_without_a_request(arguments):
    client = FakeClient()
    with pytest.raises(OctopaiError):
        OctopaiService(client).search_assets(**arguments)
    assert not client.calls


def test_location_ignores_case_and_finds_columns_that_have_only_a_container_path():
    in_path = {**column("amount", "Sales", _key=key("p")), "databaseName": "", "containerObjectPath": "north.north"}
    in_fields = {**column("amount", "sales", _key=key("f")), "databaseName": "north", "schemaName": "NORTH"}
    items = [in_path, in_fields, column("amount", "sales"), {**in_path, "_key": key("o"), "tableName": "sales_old"},
             {**in_path, "_key": key("m"), "containerObjectPath": "far_north.far_north"}]
    service = OctopaiService(FakeClient(items))
    for location in (dict(schema="North"), dict(database="NORTH"), dict(schema="north", database="north")):
        found = service.search_assets("amount", "column", table="SALES", **location).assets
        assert {a.asset_key for a in found} == {key("p"), key("f")}


def test_location_scan_pages_through_everything_once(monkeypatch):
    monkeypatch.setattr(service_module, "SCAN_PAGE", 4)
    monkeypatch.setattr(service_module, "SCAN_PAGES", 2)
    client = FakeClient([item(f"t{n}", schema="north" if n % 3 == 0 else "south", _key=key(f"x{n}")) for n in range(30)])
    service, found, cursor, notes = OctopaiService(client), [], None, 0
    while True:
        page = service.search_assets("t", schema="north", limit=2, cursor=cursor)
        found += [a.name for a in page.assets]
        cursor, notes = page.cursor, notes + bool(page.note)
        if not page.has_more:
            break
    assert found == [f"t{n}" for n in range(0, 30, 3)]
    rare = OctopaiService(client).search_assets("t", schema="nowhere")
    assert rare.has_more and rare.cursor == "8" and "Only the first 8" in rare.note


def test_no_match_says_what_to_try():
    page = OctopaiService(FakeClient()).search_assets("nothing")
    assert page.assets == [] and "No match in Octopai" in page.note


# --- lineage ---

def test_cycle_ends():
    service = OctopaiService(FakeClient([item("a"), item("b")], [("a", "b"), ("b", "a")]))
    impact = service.analyze_impact(key("a"))
    assert impact.affected_count == 1 and not impact.truncated
    sources = service.trace_sources(key("a"))
    assert sources.source_count == 0 and "circular" in sources.note
    assert sorted(service.get_lineage(key("a"), "downstream").edges) == [(1, 2), (2, 1)]


def test_self_loop_does_not_hide_an_asset():
    service = OctopaiService(FakeClient([item("a"), item("b")], [("a", "a"), ("a", "b")]))
    assert service.analyze_impact(key("a")).affected_count == 1


def test_no_lineage_is_not_called_no_dependencies():
    service = OctopaiService(FakeClient([item("alone")]))
    for result in (service.get_lineage(key("alone"), "upstream"), service.analyze_impact(key("alone")),
                   service.trace_sources(key("alone"))):
        assert result.note.startswith("No lineage found in Octopai") and not result.truncated


def test_disconnected_and_unknown_nodes_are_left_out():
    graph = LineageGraph(item("a"), "downstream")
    graph.add({"nodes": [item("b"), item("island")], "edges": [
        {"_from": key("a"), "_to": key("b")}, {"_from": key("b"), "_to": key("missing")}]})
    assert set(graph.walk(5)[0]) == {key("a"), key("b")}
    empty = LineageGraph(item("a"), "upstream")
    empty.add({"nodes": [], "edges": None})
    assert empty.walk(3)[0] == {key("a"): 0}


def test_lineage_continues_through_jobs_where_octopai_stops():
    names = ["src", "job1", "mid", "job2", "dash"]
    items = [item("src"), job("job1"), item("mid"), job("job2"), report("dash")]
    service = OctopaiService(FakeClient(items, list(zip(names, names[1:])), opaque=["job1", "job2"]))
    impact = service.analyze_impact(key("src"))
    assert impact.affected_count == 4 and not impact.truncated
    assert impact.reports[0].path == ["demo.src", "jobs/job1", "demo.mid", "jobs/job2", "Finance/Demo/dash"]
    assert impact.reports[0].hops == 4
    source = service.trace_sources(key("dash")).sources
    assert [s.full_path for s in source] == ["demo.src"] and source[0].path[-1] == "Finance/Demo/dash"


def test_shortest_path_to_a_report():
    items = [item("a"), item("b"), item("c"), report("r")]
    impact = OctopaiService(FakeClient(items, [("a", "b"), ("b", "c"), ("c", "r"), ("b", "r")])).analyze_impact(key("a"))
    assert impact.reports[0].path == ["demo.a", "demo.b", "Finance/Demo/r"]


def test_edges_point_in_the_direction_data_flows():
    for direction, start in (("downstream", "a"), ("upstream", "b")):
        result = chain("a", "b").get_lineage(key(start), direction)
        names = {n.id: n.full_path for n in result.nodes}
        assert [(names[x], names[y]) for x, y in result.edges] == [("demo.a", "demo.b")]


def test_depth_limit_is_reported():
    result = chain("a", "b", "c", "d").get_lineage(key("a"), "downstream", depth=2)
    assert len(result.nodes) == 3 and result.truncated and "depth limit" in result.truncation_reasons[0]
    assert not chain("a", "b", "c").get_lineage(key("a"), "downstream", depth=2).truncated


def test_node_limit_is_reported_and_keeps_the_nearest():
    items = [item("a")] + [item(f"t{n}") for n in range(5)]
    service = OctopaiService(FakeClient(items, [("a", f"t{n}") for n in range(5)]))
    cut = service.get_lineage(key("a"), "downstream", max_nodes=3)
    assert len(cut.nodes) == 4 and cut.truncated and len(cut.edges) == 3
    assert not service.get_lineage(key("a"), "downstream", max_nodes=5).truncated


def test_links_octopai_never_returns_are_reported():
    impact = OctopaiService(FakeClient([item("a", outs=4), item("b")], [("a", "b")])).analyze_impact(key("a"))
    assert impact.truncated and "minimum" in impact.note


def test_request_limit_stops_and_the_same_call_continues(monkeypatch):
    monkeypatch.setattr(service_module, "MAX_REQUESTS", 3)
    names = [f"j{n}" for n in range(7)]
    client = FakeClient([job(n) for n in names], list(zip(names, names[1:])), opaque=names)
    service = OctopaiService(client)
    first = service.analyze_impact(key("j0"), depth=10)
    assert first.truncated and len(client.calls) == 3
    for _ in range(3):
        last = service.analyze_impact(key("j0"), depth=10)
    assert last.affected_count == 6 and not last.truncated


def test_time_limit_stops(monkeypatch):
    monkeypatch.setattr(service_module, "MAX_SECONDS", -1)
    assert chain("a", "b", "c", opaque=["b"]).analyze_impact(key("a")).truncated


def test_lists_are_cut_but_counts_are_not():
    items = [item("a")] + [item(f"t{n}") for n in range(5)] + [report(f"r{n}") for n in range(4)]
    edges = [("a", i["objectName"]) for i in items[1:]]
    impact = OctopaiService(FakeClient(items, edges)).analyze_impact(key("a"), max_items=2)
    assert (impact.affected_count, impact.report_count, len(impact.reports), len(impact.other_assets)) == (9, 4, 2, 2)
    assert impact.omitted_from_lists == 5


def test_column_impact_groups_report_columns_and_hints_when_no_report():
    fields = [column(f"f{n}", "", "TABLEAU", "REPORT", containerObjectPath="Finance", containerObjectName="Demo")
              for n in range(2)]
    service = OctopaiService(FakeClient([column("amount", "sales"), *fields], [("amount", "f0"), ("amount", "f1")]))
    impact = service.analyze_impact(key("amount"), "column")
    assert impact.report_count == 1 and impact.reports[0].report == "Finance/Demo" and impact.affected_count == 2
    lonely = OctopaiService(FakeClient([column("amount", "sales")])).analyze_impact(key("amount"), "column")
    assert "cross_system" in lonely.note
    table = OctopaiService(FakeClient([item("a"), item("b")], [("a", "b")])).analyze_impact(key("a"))
    assert "may still use" in table.note and "cross_system" not in table.note


def test_wrong_level_and_unknown_key_give_the_next_step():
    service = OctopaiService(FakeClient([column("amount", "sales")]))
    with pytest.raises(OctopaiError, match='level="column"'):
        service.analyze_impact(key("amount"))
    for call in (service.analyze_impact, service.trace_sources, service.get_asset):
        with pytest.raises(OctopaiError, match="Call search_assets"):
            call(key("nope"))


def test_lineage_and_connections_are_cached():
    service = chain("a", "b")
    for _ in range(2):
        service.analyze_impact(key("a"))
        service.list_connections()
    assert len(service._client.calls) == 2


# --- details ---

def hub_row(name="sales", path="demo", **extra):
    return {"oBJECT_NAME": name, "oBJECT_PATH": path, "aBG_STATUS": "0", "oBJECT_DESCRIPTION": "", "oWNER": "", **extra}


def details(row):
    hub = {mapping.hub_id("sales", "Physical", "TABLE", "IMPALA", "demo"): row}
    return OctopaiService(FakeClient([item("sales")], hub=hub)).get_asset(key("sales"))


def test_details_are_returned_and_empty_fields_are_null():
    result = details(hub_row(oBJECT_DESCRIPTION="Daily sales"))
    assert result.details_found and result.description == "Daily sales" and result.owner is None and result.status is None
    assert details(hub_row(eXPRESSION="demo")).expression is None and details(hub_row(eXPRESSION="a+b")).expression == "a+b"
    assert details(hub_row(aBG_STATUS="3")).status == "Not for use"
    assert details(hub_row(aBG_STATUS=9)).status == "unknown code 9"


@pytest.mark.parametrize("row", [hub_row(path="other"), hub_row(name="other"), None])
def test_a_different_asset_is_never_accepted(row):
    result = details(row and {**row, "oBJECT_DESCRIPTION": "wrong"})
    assert not result.details_found and result.description is None and "unknown" in result.note


def test_failed_lookup_still_returns_the_identity():
    result = details(OctopaiError("timeout"))
    assert result.full_path == "demo.sales" and "lookup failed" in result.note


def test_impala_database_is_shown_once_but_kept_in_the_hub_path():
    table = {**item("sales"), "databaseName": "north", "schemaName": "NORTH", "folder": "north.north"}
    assert mapping.full_path_of(table) == "north.sales" and mapping.hub_candidates(table)[0] == "north.NORTH"


def test_repeated_paths_are_shown_once():
    by_path = {**column("amount", "sales"), "databaseName": "", "containerObjectPath": "north.north", "objectType": "File"}
    assert mapping.full_path_of(by_path) == "north.sales.amount" and mapping.kind_of(by_path) == "file_column"
    assert mapping.full_path_of({**job("load"), "folder": "cml/Demo/cml/Demo"}) == "cml/Demo/load"
    assert mapping.full_path_of({**job("load"), "folder": "ab/ac"}) == "ab/ac/load"


def test_sql_server_path_drops_the_server_name():
    path, ids = mapping.hub_candidates(item("p_load", "SQLS", "DATABASE", "SQL_STORED_PROCEDURE", folder="SRV.db.dbo"))
    assert path == "db.dbo" and ids[0] == mapping.hub_id("p_load", "Physical", "SQL_STORED_PROCEDURE", "SQL Server", "db.dbo")
