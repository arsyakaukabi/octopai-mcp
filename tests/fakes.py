"""A small in-memory Octopai with invented assets."""

from collections import Counter

from octopai_tools.client import OctopaiError


def key(name):
    return name.encode().hex().upper().ljust(32, "0")[:32]


def item(name, tool="IMPALA", tool_type="DATABASE", object_type="TABLE", schema="demo", **extra):
    return {"_key": key(name), "objectName": name, "toolName": tool, "toolType": tool_type, "objectType": object_type,
            "databaseName": schema, "schemaName": "", "folder": schema, "connLogicName": "Demo", "ins": 0, "outs": 0, **extra}


def column(name, table, tool="IMPALA", tool_type="DB", **extra):
    return {"_key": key(name), "assetName": name, "tableName": table, "toolName": tool, "toolType": tool_type,
            "objectType": "TABLE", "databaseName": "demo", "schemaName": "", "ins": 0, "outs": 0, **extra}


class FakeClient:
    """opaque: nodes that a multi-hop request does not follow, like ETL jobs in Octopai."""

    def __init__(self, items=(), edges=(), opaque=(), hub=()):
        self.items = {i["_key"]: i for i in items}
        self.edges = [(key(a), key(b)) for a, b in edges]
        outs, ins = Counter(a for a, _ in self.edges), Counter(b for _, b in self.edges)
        for k, i in self.items.items():
            i["outs"], i["ins"] = i["outs"] or outs[k], i["ins"] or ins[k]
        self.opaque, self.hub, self.calls = {key(o) for o in opaque}, dict(hub), []

    def request(self, method, path, body):
        self.calls.append(body)
        if path.endswith("query"):
            rows = [i for i in self.items.values() if ("assetName" in i) == (body["assetType"] == 2)
                    and body["AssetNames"][0].lower() in (i.get("objectName") or i.get("assetName")).lower()
                    and body.get("ObjectType", i["objectType"]) == i["objectType"]]
            return {"items": rows[body["Offset"]: body["Offset"] + body["limit"]], "hasMore": False, "cursorId": None}
        start = self.items.get(body["assetKey"])
        if start is None or ("assetName" in start) != (body["assetType"] == 2):
            return {"nodes": [], "edges": [], "startNode": None}
        a, b = (0, 1) if body["direction"] == 2 else (1, 0)
        seen, frontier, edges = {start["_key"]: 0}, [start["_key"]], []
        for k in frontier:
            if seen[k] >= body["depth"] or (k in self.opaque and k != start["_key"]):
                continue
            for edge in self.edges:
                if edge[a] == k:
                    if edge[b] not in seen:
                        if len(seen) > body["limit"]:
                            continue
                        seen[edge[b]] = seen[k] + 1
                        frontier.append(edge[b])
                    edges.append({"_from": edge[0], "_to": edge[1]})
        return {"nodes": [self.items[k] for k in seen], "edges": edges, "startNode": start}

    def graphql(self, name, object_id, user_id):
        self.calls.append(object_id)
        found = self.hub.get(object_id)
        if isinstance(found, OctopaiError):
            raise found
        return {"oBG": {"getObjectDetails": [found] if found else []}}

    def connections(self):
        self.calls.append("connections")
        return [{"CONNECTION_ID": 1, "CONNECTION_NAME": "Demo", "MODULE_TYPE": "DB", "MODULE_NAME": "IMPALA"}]
