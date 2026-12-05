/**
 * Panel data freshness after mutations: closing the wizard / operation dialog
 * and the Refresh button must reload everything that may have changed, and a
 * successful ACL provision must invalidate the cached target ACL.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fixture, html } from "@open-wc/testing";
import {
  createMockHass,
  createNode,
  createEndpoint,
  createBinding,
  createACLEntry,
  queryShadowAll,
} from "./test-utils";
import type {
  ACLEntry,
  Binding,
  BindingWizardState,
  MatterEndpoint,
  MatterNode,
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
  _selectedSourceNode: MatterNode | null;
  _selectedSourceEndpoint: MatterEndpoint | null;
  _bindings: Binding[];
  _targetACLCache: Map<number, ACLEntry[]>;
  _bindingWizard: BindingWizardState | null;
  _executeACLStep(): Promise<void>;
  _closeBindingWizard(): void;
  _closeOperationProgress(): void;
}

async function settle(el: HTMLElement): Promise<void> {
  for (let i = 0; i < 10; i++) {
    await new Promise((r) => setTimeout(r, 0));
    await (el as unknown as { updateComplete: Promise<unknown> }).updateComplete;
  }
}

const switchNode = createNode({
  nodeId: 1,
  name: "Switch",
  endpoints: [createEndpoint({ id: 1, hasBindingCluster: true })],
});
const lightNode = createNode({ nodeId: 2, name: "Light" });
const binding = createBinding({ nodeId: 1, endpointId: 1, targetNodeId: 2 });

describe("MatterBindingPanel data refresh", () => {
  let element: MatterBindingPanel;
  let panel: PanelInternals;

  beforeEach(async () => {
    vi.clearAllMocks();
    mocked.listGroups.mockResolvedValue({ groups: [] });
    mocked.listNodes.mockResolvedValue({ nodes: [switchNode, lightNode] });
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

  function selectSwitchEndpoint(): void {
    panel._selectedSourceNode = switchNode;
    panel._selectedSourceEndpoint = switchNode.endpoints[0];
    panel._bindings = [];
  }

  it("re-reads the target ACL after the wizard provisions it", async () => {
    // Overview finds the binding; target ACL is cached as empty (missing).
    mocked.listBindings.mockResolvedValue({ bindings: [binding] });
    panel._closeOperationProgress();
    await settle(element);
    expect(panel._targetACLCache.get(2)).toEqual([]);

    panel._bindingWizard = {
      currentStep: "acl",
      sourceNode: switchNode,
      sourceEndpoint: switchNode.endpoints[0],
      targetNode: lightNode,
      targetEndpoint: lightNode.endpoints[1],
      clusterId: 6,
      selectedPrivilege: 3,
      bindingInProgress: false,
      aclInProgress: false,
      verifyInProgress: false,
    };
    mocked.provisionACL.mockResolvedValue({
      success: true,
      message: "ok",
      acl_entries_count: 2,
    } as ProvisionACLResponse);
    const granted = createACLEntry({ subjects: [1], privilege: 3 });
    mocked.listACL.mockResolvedValue({ success: true, entries: [granted] });

    await panel._executeACLStep();
    panel._closeBindingWizard();
    await settle(element);

    expect(panel._targetACLCache.get(2)).toEqual([granted]);
  });

  it("reloads the Devices tab bindings when the wizard closes", async () => {
    selectSwitchEndpoint();
    mocked.listBindings.mockResolvedValue({ bindings: [binding] });

    panel._closeBindingWizard();
    await settle(element);

    expect(panel._bindings).toEqual([binding]);
  });

  it("reloads the Devices tab bindings when the operation dialog closes", async () => {
    selectSwitchEndpoint();
    mocked.listBindings.mockResolvedValue({ bindings: [binding] });

    panel._closeOperationProgress();
    await settle(element);

    expect(panel._bindings).toEqual([binding]);
  });

  it("Refresh reloads bindings, overview and target ACLs", async () => {
    selectSwitchEndpoint();
    mocked.listBindings.mockResolvedValue({ bindings: [binding] });
    panel._targetACLCache = new Map([[2, []]]);
    const granted = createACLEntry({ subjects: [1], privilege: 3 });
    mocked.listACL.mockResolvedValue({ success: true, entries: [granted] });
    mocked.listBindings.mockClear();
    mocked.listNodes.mockClear();

    const refresh = queryShadowAll<HTMLButtonElement>(element, ".header button").find(
      (b) => b.textContent?.trim() === "Refresh"
    );
    refresh!.click();
    await settle(element);

    expect(mocked.listNodes).toHaveBeenCalledTimes(1);
    expect(panel._bindings).toEqual([binding]);
    expect(
      (element as unknown as { _allBindings: unknown[] })._allBindings
    ).toHaveLength(1);
    expect(panel._targetACLCache.get(2)).toEqual([granted]);
  });
});
