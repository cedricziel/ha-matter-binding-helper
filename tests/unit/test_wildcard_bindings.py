"""Wildcard (cluster omitted) bindings, per the optional Binding Cluster field (#335)."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.matter_binding_helper.matter import acl, bindings
from custom_components.matter_binding_helper.matter.acl import (
    acl_entry_exists,
    build_acl_entry_for_binding,
    build_group_acl_entry,
    remove_acl_entry,
)
from custom_components.matter_binding_helper.matter.models import (
    ACLEntry,
    ACLProvisioningResult,
    ACLTarget,
    BindingEntry,
)
from custom_components.matter_binding_helper.matter.utils import (
    format_cluster,
    get_cluster_privilege,
)

OPERATE, ADMIN, CASE = 3, 5, 2
ON_OFF, LEVEL = 6, 8


def _entry(cluster, endpoint=1, subjects=(10,)):
    return ACLEntry(
        privilege=OPERATE,
        auth_mode=CASE,
        subjects=list(subjects),
        targets=[ACLTarget(cluster=cluster, endpoint=endpoint)],
        fabric_index=1,
    )


ADMIN_ENTRY = ACLEntry(
    privilege=ADMIN, auth_mode=CASE, subjects=[112233], targets=[], fabric_index=1
)


def test_wildcard_helpers():
    assert format_cluster(None) == "any cluster"
    assert format_cluster(6) == "0x0006"
    assert get_cluster_privilege(None) == OPERATE


def test_wildcard_acl_entry_grants_whole_endpoint():
    entry = build_acl_entry_for_binding(10, 1, None)
    assert entry["privilege"] == OPERATE
    assert entry["subjects"] == [10]
    assert entry["targets"][0]["cluster"] is None
    assert entry["targets"][0]["endpoint"] == 1

    group = build_group_acl_entry(5, None, 1)
    assert group["targets"][0]["cluster"] is None


def test_cluster_grant_does_not_satisfy_wildcard_binding():
    # An On/Off-only grant is not enough for "any cluster"...
    assert not acl_entry_exists([_entry(ON_OFF)], 10, 1, None)
    # ...but an any-cluster grant satisfies both.
    assert acl_entry_exists([_entry(None)], 10, 1, None)
    assert acl_entry_exists([_entry(None)], 10, 1, ON_OFF)


@pytest.mark.asyncio
async def test_wildcard_removal_keeps_cluster_specific_grants():
    current = [ADMIN_ENTRY, _entry(ON_OFF), _entry(None)]
    write = AsyncMock(return_value=ACLProvisioningResult(success=True, message="ok"))
    # Second read is the read-after-write check: the any-cluster grant is gone.
    get_acl = AsyncMock(side_effect=[current, [ADMIN_ENTRY, _entry(ON_OFF)]])
    with (
        patch.object(acl, "get_acl", get_acl),
        patch.object(acl, "write_acl", write),
    ):
        result = await remove_acl_entry(
            MagicMock(), 2, 10, target_endpoint_id=1, wildcard_cluster_only=True
        )

    assert result.success, result.message

    written = write.call_args.args[2]
    kept = [t["cluster"] for e in written[1:] for t in e["targets"]]
    assert kept == [ON_OFF]  # any-cluster grant removed, On/Off grant kept


def test_clusters_to_clean():
    deleted = [
        BindingEntry(node_id=1, endpoint_id=1, cluster_id=ON_OFF, target_node_id=2),
        BindingEntry(node_id=1, endpoint_id=1, cluster_id=None, target_node_id=2),
        BindingEntry(node_id=1, endpoint_id=1, cluster_id=ON_OFF, target_node_id=2),
        BindingEntry(node_id=1, endpoint_id=1, cluster_id=LEVEL, target_node_id=2),
    ]
    assert bindings._clusters_to_clean(None, deleted) == [ON_OFF, None, LEVEL]
    assert bindings._clusters_to_clean(LEVEL, deleted) == [LEVEL]
