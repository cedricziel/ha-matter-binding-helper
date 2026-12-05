"""A device-less fake of the raw python-matter-server client.

Simulates the two backends' fabric-scoped + set_acl_entry semantics so the
higher-level flows (write_acl, …) can be exercised in milliseconds. It mimics
the *raw* client surface that ``RealMatterClient`` wraps, so it plugs into the
integration via the direct-connection slot:

    hass.data[DOMAIN] = {"e": {"connection": SimpleNamespace(client=fake)}}

``backend="python"`` accepts camelCase ACL keys (chip); ``backend="matterjs"``
reads snake_case (``auth_mode`` / target ``device_type``) and rejects an entry
with CONSTRAINT_ERROR when those keys are absent — exactly the divergence the
dual-key fix targets.

``self_acl_filter=True`` mimics matterjs-server >= 1.6: ``set_acl_entry`` strips
every subject equal to the target node's own id (its "self-ACL" filter, which
ignores the auth mode, so it also hits a Group entry whose group id equals the
node id), drops entries left without subjects, and still reports success.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

CONSTRAINT_ERROR = 0x87  # 135
RESOURCE_EXHAUSTED = 0x89  # 137
NOT_FOUND = 0x8B  # 139
INVALID_COMMAND = 0x85  # 133
UNSUPPORTED_ACCESS = 0x7E  # 126
INVALID_ACTION = 0x80  # 128

GROUP_KEY_MAP_PATH = "0/63/0"
ACL_PATH = "0/31/0"
GROUP_TABLE_PATH = "0/63/1"


def _write_status(attribute_path: str, status: int) -> list[dict[str, Any]]:
    """A write_attribute answer in the shape the matter-server client returns."""
    endpoint, cluster, attribute = (int(p) for p in attribute_path.split("/"))
    return [
        {
            "Path": {
                "EndpointId": endpoint,
                "ClusterId": cluster,
                "AttributeId": attribute,
            },
            "Status": status,
        }
    ]


def _has_any(struct: dict[str, Any], name: str, tag: str) -> bool:
    return name in struct or tag in struct


def _has_acl_mandatory_fields(entry: dict[str, Any]) -> bool:
    """AccessControlEntryStruct subjects/targets and every target's
    cluster/endpoint/deviceType are mandatory (nullable, not optional)."""
    if not (_has_any(entry, "subjects", "3") and _has_any(entry, "targets", "4")):
        return False
    targets = entry.get("targets", entry.get("4")) or []
    return all(
        _has_any(t, "cluster", "0")
        and _has_any(t, "endpoint", "1")
        and _has_any(t, "deviceType", "2")
        for t in targets
    )


class FakeStatusError(Exception):
    """Mimics a matter-server command failure carrying an IM status code."""

    def __init__(self, status: int, text: str) -> None:
        super().__init__(f"{text} (code {status})")
        self.status = status


# Stand-ins for the chip command objects (chip isn't installed in unit tests).
# Field names match chip's so the fake dispatches like a device would.
@dataclass
class KeySetWrite:
    groupKeySetID: int


@dataclass
class KeySetRemove:
    groupKeySetID: int


@dataclass
class KeySetReadAllIndices:
    pass


@dataclass
class AddGroup:
    groupID: int
    groupName: str


@dataclass
class RemoveGroup:
    groupID: int


def patch_group_commands(monkeypatch) -> None:
    """Swap the chip command builders for the fake command stand-ins."""
    from custom_components.matter_binding_helper.matter import group_keys, groups

    monkeypatch.setattr(
        group_keys, "_build_key_set_write_command", lambda ks, key: KeySetWrite(ks)
    )
    monkeypatch.setattr(group_keys, "_build_key_set_remove_command", KeySetRemove)
    monkeypatch.setattr(
        group_keys, "_build_key_set_read_all_indices_command", KeySetReadAllIndices
    )
    monkeypatch.setattr(group_keys, "_build_remove_group_command", RemoveGroup)
    monkeypatch.setattr(groups, "_add_group_command", AddGroup)
    monkeypatch.setattr(groups, "_remove_group_command", RemoveGroup)


class FakeNode:
    def __init__(self, node_id: int, available: bool = True) -> None:
        self.node_id = node_id
        self.available = available
        self.endpoints: dict[int, Any] = {}


class FakeMatterClient:
    """Raw-style fake Matter client for device-less flow tests."""

    def __init__(
        self,
        backend: str = "python",
        node_ids: tuple[int, ...] = (1,),
        fabric_index: int = 1,
        self_acl_filter: bool = False,
    ) -> None:
        self.backend = backend
        self.self_acl_filter = self_acl_filter
        self.acl_attribute_writes: list[tuple[int, list[dict[str, Any]]]] = []
        self.fabric = fabric_index
        self._nodes = [FakeNode(n) for n in node_ids]
        self.attrs: dict[tuple[int, str], Any] = {}
        self.acl: dict[int, list[dict[str, Any]]] = {}
        # GroupKeyManagement / Groups simulation. Every node starts with only the
        # IPK (key set 0) and a small key-set table, like real devices.
        self.max_key_sets = 3  # including the IPK
        self.key_sets: dict[int, set[int]] = {n: {0} for n in node_ids}
        self.group_table: dict[int, dict[int, set[int]]] = {n: {} for n in node_ids}
        self.commands: list[tuple[int, int, Any]] = []

    # --- raw client surface -------------------------------------------------
    def get_nodes(self) -> list[FakeNode]:
        return self._nodes

    async def read_attribute(self, node_id: int, attribute_path: str) -> Any:
        if attribute_path.endswith(
            "/62/5"
        ):  # OperationalCredentials.CurrentFabricIndex
            return {attribute_path: self.fabric}
        if attribute_path.endswith("/31/0"):  # AccessControl.ACL
            return {attribute_path: list(self.acl.get(node_id, []))}
        if attribute_path == GROUP_TABLE_PATH:
            table = self.group_table.get(node_id, {})
            return {
                attribute_path: [
                    {"groupId": gid, "endpoints": sorted(eps), "fabricIndex": 1}
                    for gid, eps in sorted(table.items())
                    if eps
                ]
            }
        return {attribute_path: self.attrs.get((node_id, attribute_path), [])}

    async def write_attribute(self, node_id: int, attribute_path: str, value: Any):
        if attribute_path == ACL_PATH:
            return self._write_acl_attribute(node_id, value)
        self.attrs[(node_id, attribute_path)] = value
        return _write_status(attribute_path, 0)

    def _write_acl_attribute(
        self, node_id: int, value: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Generic write of the fabric-scoped ACL list (camelCase or TLV tags).

        Like a device, an entry must carry the accessing fabric's index; the
        written list replaces this fabric's ACL. No self-ACL filter applies here.

        Like rs-matter behind matterjs-server 1.6 (seen in e2e), an entry or
        target that omits a mandatory *nullable* field (entry ``subjects`` /
        ``targets``, target ``cluster`` / ``endpoint`` / ``deviceType``) does not
        decode: the write answers INVALID_ACTION (0x80) and nothing is stored.
        Those fields must be sent, as null when empty.
        """
        self.acl_attribute_writes.append((node_id, value))
        if not all(_has_acl_mandatory_fields(raw) for raw in value):
            return _write_status(ACL_PATH, INVALID_ACTION)
        entries = []
        for raw in value:
            fabric = raw.get("fabricIndex", raw.get("254"))
            if fabric != self.fabric:
                raise FakeStatusError(CONSTRAINT_ERROR, "Constraint error")
            auth_mode = raw.get("authMode", raw.get("2"))
            targets = raw.get("targets", raw.get("4"))
            entries.append(
                {
                    "privilege": raw.get("privilege", raw.get("1")),
                    "authMode": auth_mode,
                    "auth_mode": auth_mode,
                    "subjects": raw.get("subjects", raw.get("3")),
                    "targets": [
                        {
                            "cluster": t.get("cluster", t.get("0")),
                            "endpoint": t.get("endpoint", t.get("1")),
                            "deviceType": t.get("deviceType", t.get("2")),
                            "device_type": t.get("deviceType", t.get("2")),
                        }
                        for t in targets
                    ]
                    if targets
                    else None,
                    "fabricIndex": fabric,
                }
            )
        self.acl[node_id] = entries
        return _write_status(ACL_PATH, 0)

    def group_key_map(self, node_id: int) -> list[tuple[int, int]]:
        """The node's GroupKeyMap as (groupId, groupKeySetID) pairs."""
        entries = self.attrs.get((node_id, GROUP_KEY_MAP_PATH), [])
        result = []
        for e in entries:
            gid = e.get("groupId", e.get("1"))
            ksid = e.get("groupKeySetID", e.get("2"))
            result.append((int(gid), int(ksid)))
        return sorted(result)

    def set_group_key_map(self, node_id: int, pairs: list[tuple[int, int]]) -> None:
        self.attrs[(node_id, GROUP_KEY_MAP_PATH)] = [
            {"groupId": g, "groupKeySetID": k, "fabricIndex": self.fabric}
            for g, k in pairs
        ]

    async def send_device_command(
        self, node_id: int, endpoint_id: int, command: Any
    ) -> Any:
        self.commands.append((node_id, endpoint_id, command))
        key_sets = self.key_sets.setdefault(node_id, {0})
        if isinstance(command, KeySetWrite):
            ks = command.groupKeySetID
            if ks == 0:
                raise FakeStatusError(INVALID_COMMAND, "Invalid command")
            # Writing an existing id overwrites in place; a new id needs a slot.
            if ks not in key_sets and len(key_sets) >= self.max_key_sets:
                raise FakeStatusError(RESOURCE_EXHAUSTED, "Resource exhausted")
            key_sets.add(ks)
            return None
        if isinstance(command, KeySetRemove):
            ks = command.groupKeySetID
            if ks == 0:
                raise FakeStatusError(INVALID_COMMAND, "Invalid command")
            if ks not in key_sets:
                raise FakeStatusError(NOT_FOUND, "Not found")
            key_sets.discard(ks)
            return None
        if isinstance(command, KeySetReadAllIndices):
            return {"groupKeySetIDs": sorted(key_sets)}
        if isinstance(command, AddGroup):
            if not any(g == command.groupID for g, _ in self.group_key_map(node_id)):
                return {"status": UNSUPPORTED_ACCESS, "groupID": command.groupID}
            table = self.group_table.setdefault(node_id, {})
            table.setdefault(command.groupID, set()).add(endpoint_id)
            return {"status": 0, "groupID": command.groupID}
        if isinstance(command, RemoveGroup):
            eps = self.group_table.setdefault(node_id, {}).get(command.groupID)
            if not eps or endpoint_id not in eps:
                return {"status": NOT_FOUND, "groupID": command.groupID}
            eps.discard(endpoint_id)
            return {"status": 0, "groupID": command.groupID}
        raise NotImplementedError(type(command).__name__)

    async def send_command(self, command: str, **kwargs: Any) -> Any:
        if command == "set_acl_entry":
            return self._set_acl_entry(kwargs["node_id"], kwargs["entry"])
        raise NotImplementedError(command)

    # --- set_acl_entry simulation ------------------------------------------
    def _set_acl_entry(
        self, node_id: int, entries: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        results = []
        normalized = []
        for entry in entries:
            status = self._acl_status(entry)
            results.append({"Status": status})
            if status == 0:
                normalized.append(entry)
        if all(r["Status"] == 0 for r in results):
            if self.self_acl_filter:
                normalized = self._strip_self_subjects(node_id, normalized)
            self.acl[node_id] = normalized
        return results

    @staticmethod
    def _strip_self_subjects(
        node_id: int, entries: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """matterjs-server >= 1.6 setAclEntry: drop subjects equal to node_id."""
        kept = []
        for entry in entries:
            subjects = entry.get("subjects")
            if not subjects:
                kept.append(entry)
                continue
            remaining = [s for s in subjects if int(s) != node_id]
            if remaining:
                kept.append({**entry, "subjects": remaining})
        return kept

    def _acl_status(self, entry: dict[str, Any]) -> int:
        if self.backend == "matterjs":
            # matter.js reads snake_case auth_mode and target device_type; absence
            # of those keys yields a malformed entry the device rejects.
            if "auth_mode" not in entry:
                return CONSTRAINT_ERROR
            for target in entry.get("targets") or []:
                if "device_type" not in target and target.get("endpoint") is not None:
                    return CONSTRAINT_ERROR
            return 0
        # python-matter-server (chip) reads camelCase.
        if "authMode" not in entry:
            return CONSTRAINT_ERROR
        return 0
