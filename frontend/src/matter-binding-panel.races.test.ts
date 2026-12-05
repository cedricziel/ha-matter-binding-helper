/**
 * Concurrent load races: a slow response for a previous selection must not
 * overwrite the current one, and overlapping overview loads must not let an
 * older run's result win.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fixture, html } from "@open-wc/testing";
import {
  createMockHass,
  createNode,
  createEndpoint,
  createBinding,
} from "./test-utils";
import type {
  Binding,
  BindingWithContext,
  ListBindingsResponse,
  MatterEndpoint,
  MatterNode,
} from "./types";

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return Object.fromEntries(Object.keys(actual).map((k) => [k, vi.fn()]));
});

import * as api from "./api";
import "./matter-binding-panel";
import type { MatterBindingPanel } from "./matter-binding-panel";

const mocked = vi.mocked(api);

interface PanelInternals {
  _nodes: MatterNode[];
  _selectedSourceNode: MatterNode | null;
  _bindings: Binding[];
  _allBindings: BindingWithContext[];
  _handleEndpointSelected(e: CustomEvent<{ endpoint: MatterEndpoint }>): void;
  _loadOverviewData(): Promise<void>;
}

async function settle(el: HTMLElement): Promise<void> {
  for (let i = 0; i < 10; i++) {
    await new Promise((r) => setTimeout(r, 0));
    await (el as unknown as { updateComplete: Promise<unknown> }).updateComplete;
  }
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

const switchNode = createNode({
  nodeId: 1,
  endpoints: [
    createEndpoint({ id: 1, hasBindingCluster: true }),
    createEndpoint({ id: 2, hasBindingCluster: true }),
  ],
});
const bindingEp1 = createBinding({ nodeId: 1, endpointId: 1, targetNodeId: 2 });
const bindingEp2 = createBinding({ nodeId: 1, endpointId: 2, targetNodeId: 3 });

describe("MatterBindingPanel load races", () => {
  let element: MatterBindingPanel;
  let panel: PanelInternals;

  beforeEach(async () => {
    vi.clearAllMocks();
    mocked.listGroups.mockResolvedValue({ groups: [] });
    mocked.listNodes.mockResolvedValue({ nodes: [] });
    mocked.listBindings.mockResolvedValue({ bindings: [] });
    mocked.listACL.mockResolvedValue({ success: true, entries: [] });

    element = await fixture<MatterBindingPanel>(html`
      <matter-binding-helper-panel .hass=${createMockHass()}></matter-binding-helper-panel>
    `);
    await settle(element);
    panel = element as unknown as PanelInternals;
  });

  afterEach(() => {
    element?.remove();
  });

  it("shows the bindings of the last selected endpoint when responses arrive out of order", async () => {
    panel._nodes = [switchNode];
    panel._selectedSourceNode = switchNode;
    const ep1 = deferred<ListBindingsResponse>();
    const ep2 = deferred<ListBindingsResponse>();
    mocked.listBindings.mockImplementation((_h, _n, endpointId) =>
      endpointId === 1 ? ep1.promise : ep2.promise
    );

    const select = (endpoint: MatterEndpoint) =>
      panel._handleEndpointSelected(new CustomEvent("endpoint-select", { detail: { endpoint } }));
    select(switchNode.endpoints[0]);
    select(switchNode.endpoints[1]);

    ep2.resolve({ bindings: [bindingEp2] });
    await settle(element);
    ep1.resolve({ bindings: [bindingEp1] });
    await settle(element);

    expect(panel._bindings).toEqual([bindingEp2]);
  });

  it("does not let an older overview load overwrite a newer one", async () => {
    // First run sees no nodes but its listBindings never gets called; make the
    // first run slow by giving it a node whose bindings call is deferred.
    const slow = deferred<ListBindingsResponse>();
    panel._nodes = [switchNode];
    mocked.listBindings.mockImplementationOnce(() => slow.promise);
    mocked.listBindings.mockResolvedValue({ bindings: [] });

    const first = panel._loadOverviewData();
    await settle(element);

    // Nodes change (e.g. refresh) and a second load is requested.
    const otherNode = createNode({
      nodeId: 5,
      endpoints: [createEndpoint({ id: 1, hasBindingCluster: true })],
    });
    const otherBinding = createBinding({ nodeId: 5, endpointId: 1, targetNodeId: 2 });
    panel._nodes = [otherNode];
    mocked.listBindings.mockResolvedValue({ bindings: [otherBinding] });
    const second = panel._loadOverviewData();

    slow.resolve({ bindings: [bindingEp1] });
    await Promise.all([first, second]);
    await settle(element);

    expect(panel._allBindings.map((b) => b.binding)).toEqual([otherBinding]);
  });

  it("does not run overlapping overview loads concurrently", async () => {
    panel._nodes = [switchNode];
    const slow = deferred<ListBindingsResponse>();
    mocked.listBindings.mockImplementationOnce(() => slow.promise);
    mocked.listBindings.mockResolvedValue({ bindings: [] });

    const first = panel._loadOverviewData();
    await settle(element);
    const second = panel._loadOverviewData();
    const third = panel._loadOverviewData();
    await settle(element);

    // Only the first run's first request is in flight; nothing else started yet.
    expect(mocked.listBindings).toHaveBeenCalledTimes(1);

    slow.resolve({ bindings: [] });
    await Promise.all([first, second, third]);

    // First run (2 endpoints) + one coalesced re-run (2 endpoints).
    expect(mocked.listBindings).toHaveBeenCalledTimes(4);
  });
});
