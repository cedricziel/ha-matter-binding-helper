/**
 * "Repair All" ACL operation: cancelling must stop the loop, and closing the
 * dialog must not be undone when the in-flight step finishes.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fixture, html } from "@open-wc/testing";
import {
  createMockHass,
  createNode,
  createEndpoint,
  createBinding,
  createBindingWithContext,
} from "./test-utils";
import type {
  ACLEntry,
  BindingWithContext,
  MatterNode,
  OperationProgressState,
  ProvisionACLResponse,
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
  _allBindings: BindingWithContext[];
  _targetACLCache: Map<number, ACLEntry[]>;
  _operationProgress: OperationProgressState | null;
  _repairAllACLs(): Promise<void>;
  _cancelOperation(): void;
  _closeOperationProgress(): void;
}

async function settle(el: HTMLElement): Promise<void> {
  for (let i = 0; i < 10; i++) {
    await new Promise((r) => setTimeout(r, 0));
    await (el as unknown as { updateComplete: Promise<unknown> }).updateComplete;
  }
}

describe("MatterBindingPanel Repair All ACLs", () => {
  let element: MatterBindingPanel;

  beforeEach(() => {
    vi.clearAllMocks();
    mocked.listGroups.mockResolvedValue({ groups: [] });
    mocked.listNodes.mockResolvedValue({ nodes: [] });
    mocked.listBindings.mockResolvedValue({ bindings: [] });
  });

  afterEach(() => {
    element?.remove();
  });

  it("stops after cancel and does not reopen the dialog once closed", async () => {
    element = await fixture<MatterBindingPanel>(html`
      <matter-binding-helper-panel .hass=${createMockHass()}></matter-binding-helper-panel>
    `);
    await settle(element);
    const panel = element as unknown as PanelInternals;

    const source = createNode({
      nodeId: 1,
      endpoints: [createEndpoint({ id: 1, hasBindingCluster: true })],
    });
    const targets = [2, 3, 4].map((id) => createNode({ nodeId: id }));
    panel._nodes = [source, ...targets];
    panel._allBindings = targets.map((t) =>
      createBindingWithContext({
        binding: createBinding({ nodeId: 1, endpointId: 1, targetNodeId: t.node_id }),
        sourceNode: source,
        sourceEndpoint: source.endpoints[0],
        targetNode: t,
        targetEndpoint: t.endpoints[1],
      })
    );
    // Empty ACLs → every binding is "missing" and needs repair.
    panel._targetACLCache = new Map(targets.map((t) => [t.node_id, []]));

    let resolveFirst!: (r: ProvisionACLResponse) => void;
    mocked.provisionACL
      .mockImplementationOnce(
        () => new Promise<ProvisionACLResponse>((r) => (resolveFirst = r))
      )
      .mockResolvedValue({ success: true, message: "ok" } as ProvisionACLResponse);

    const run = panel._repairAllACLs();
    await settle(element);
    expect(mocked.provisionACL).toHaveBeenCalledTimes(1);

    // User cancels, then clicks Done while step 1 is still in flight.
    panel._cancelOperation();
    panel._closeOperationProgress();
    await settle(element);

    resolveFirst({ success: true, message: "ok" } as ProvisionACLResponse);
    await run;
    await settle(element);

    expect(mocked.provisionACL).toHaveBeenCalledTimes(1);
    expect(panel._operationProgress).toBeNull();
  });

  it("stops writing ACLs after cancel while the dialog stays open", async () => {
    element = await fixture<MatterBindingPanel>(html`
      <matter-binding-helper-panel .hass=${createMockHass()}></matter-binding-helper-panel>
    `);
    await settle(element);
    const panel = element as unknown as PanelInternals;

    const source = createNode({
      nodeId: 1,
      endpoints: [createEndpoint({ id: 1, hasBindingCluster: true })],
    });
    const targets = [2, 3].map((id) => createNode({ nodeId: id }));
    panel._nodes = [source, ...targets];
    panel._allBindings = targets.map((t) =>
      createBindingWithContext({
        binding: createBinding({ nodeId: 1, endpointId: 1, targetNodeId: t.node_id }),
        sourceNode: source,
        sourceEndpoint: source.endpoints[0],
        targetNode: t,
        targetEndpoint: t.endpoints[1],
      })
    );
    panel._targetACLCache = new Map(targets.map((t) => [t.node_id, []]));

    let resolveFirst!: (r: ProvisionACLResponse) => void;
    mocked.provisionACL
      .mockImplementationOnce(
        () => new Promise<ProvisionACLResponse>((r) => (resolveFirst = r))
      )
      .mockResolvedValue({ success: true, message: "ok" } as ProvisionACLResponse);

    const run = panel._repairAllACLs();
    await settle(element);
    panel._cancelOperation();
    resolveFirst({ success: true, message: "ok" } as ProvisionACLResponse);
    await run;

    expect(mocked.provisionACL).toHaveBeenCalledTimes(1);
    expect(panel._operationProgress?.completed).toBe(true);
    expect(panel._operationProgress?.steps[1].status).toBe("skipped");
  });
});
