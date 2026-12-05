"""create_binding must never wipe existing bindings or add duplicates.

The Binding attribute is written as a whole list, so create_binding is a
read-modify-write. A failed read (e.g. a sleepy Thread switch timing out) must
abort the write instead of being treated as "no bindings", and re-creating an
existing binding must not append a duplicate entry.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.matter_binding_helper.const import DOMAIN
from custom_components.matter_binding_helper.matter import bindings

from .fake_matter import FakeMatterClient

SOURCE, TARGET, EP = 1, 2, 1
BINDING_PATH = f"{EP}/30/0"
ON_OFF, LEVEL = 6, 8


def _hass(fake: FakeMatterClient):
    hass = MagicMock()
    hass.data = {DOMAIN: {"e1": {"connection": SimpleNamespace(client=fake)}}}
    hass.config_entries.async_entries = lambda domain: []  # live mode
    return hass


def _existing(fake: FakeMatterClient, *clusters: int) -> None:
    fake.attrs[(SOURCE, BINDING_PATH)] = [
        {"node": TARGET, "endpoint": EP, "cluster": c, "fabricIndex": 1}
        for c in clusters
    ]


async def _create(hass, cluster_id):
    return await bindings.create_binding(
        hass,
        source_node_id=SOURCE,
        source_endpoint_id=EP,
        cluster_id=cluster_id,
        target_node_id=TARGET,
        target_endpoint_id=EP,
        verify=False,
        provision_acl=False,
    )


@pytest.fixture(autouse=True)
def _reset_failures():
    bindings._failed_binding_reads.clear()
    yield
    bindings._failed_binding_reads.clear()


@pytest.mark.asyncio
async def test_read_failure_aborts_create_without_writing():
    fake = FakeMatterClient(node_ids=(SOURCE, TARGET))
    _existing(fake, ON_OFF)
    real_read = fake.read_attribute

    async def flaky_read(node_id, attribute_path):
        if attribute_path == BINDING_PATH:
            raise RuntimeError("Failed to read attribute: timed out")
        return await real_read(node_id=node_id, attribute_path=attribute_path)

    fake.read_attribute = flaky_read
    writes = []
    real_write = fake.write_attribute

    async def spy_write(node_id, attribute_path, value):
        writes.append(attribute_path)
        await real_write(node_id=node_id, attribute_path=attribute_path, value=value)

    fake.write_attribute = spy_write

    result = await _create(_hass(fake), LEVEL)

    assert not result.success
    assert "read" in result.message.lower()
    assert BINDING_PATH not in writes
    # The existing On/Off binding is untouched.
    assert fake.attrs[(SOURCE, BINDING_PATH)][0]["cluster"] == ON_OFF


@pytest.mark.asyncio
async def test_create_appends_to_existing_bindings():
    fake = FakeMatterClient(node_ids=(SOURCE, TARGET))
    _existing(fake, ON_OFF)

    result = await _create(_hass(fake), LEVEL)

    assert result.success, result.message
    written = fake.attrs[(SOURCE, BINDING_PATH)]
    assert [e["cluster"] for e in written] == [ON_OFF, LEVEL]


@pytest.mark.asyncio
async def test_identical_binding_is_not_duplicated():
    fake = FakeMatterClient(node_ids=(SOURCE, TARGET))
    _existing(fake, ON_OFF)
    before = list(fake.attrs[(SOURCE, BINDING_PATH)])

    result = await _create(_hass(fake), ON_OFF)

    assert result.success, result.message
    assert "already exists" in result.message.lower()
    assert fake.attrs[(SOURCE, BINDING_PATH)] == before


@pytest.mark.asyncio
async def test_wildcard_is_not_a_duplicate_of_a_specific_binding():
    fake = FakeMatterClient(node_ids=(SOURCE, TARGET))
    _existing(fake, ON_OFF)

    result = await _create(_hass(fake), None)

    assert result.success, result.message
    written = fake.attrs[(SOURCE, BINDING_PATH)]
    assert len(written) == 2
    assert "cluster" not in written[1]  # wildcard: cluster omitted


@pytest.mark.asyncio
async def test_get_bindings_stays_lenient_for_display():
    fake = FakeMatterClient(node_ids=(SOURCE, TARGET))

    async def failing_read(node_id, attribute_path):
        raise RuntimeError("timed out")

    fake.read_attribute = failing_read
    assert await bindings.get_bindings(_hass(fake), SOURCE, EP) == []


@pytest.mark.asyncio
async def test_strict_read_raises_on_failure():
    fake = FakeMatterClient(node_ids=(SOURCE, TARGET))

    async def failing_read(node_id, attribute_path):
        raise RuntimeError("timed out")

    fake.read_attribute = failing_read
    with pytest.raises(bindings.BindingReadError):
        await bindings.read_bindings_strict(_hass(fake), SOURCE, EP)
