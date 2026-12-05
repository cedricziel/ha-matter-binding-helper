/**
 * Panel error-banner tests: errors set by one load/action must not be wiped
 * by an unrelated overview reload.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fixture, html } from "@open-wc/testing";
import {
  createMockHass,
  createNode,
  createEndpoint,
  createBinding,
  queryShadow,
} from "./test-utils";

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return Object.fromEntries(Object.keys(actual).map((k) => [k, vi.fn()]));
});

import * as api from "./api";
import "./matter-binding-panel";
import type { MatterBindingPanel } from "./matter-binding-panel";

const mocked = vi.mocked(api);

async function settle(el: HTMLElement): Promise<void> {
  for (let i = 0; i < 10; i++) {
    await new Promise((r) => setTimeout(r, 0));
    await (el as unknown as { updateComplete: Promise<unknown> }).updateComplete;
  }
}

describe("MatterBindingPanel error banner", () => {
  let element: MatterBindingPanel;

  beforeEach(() => {
    vi.clearAllMocks();
    mocked.listGroups.mockResolvedValue({ groups: [] });
    mocked.listBindings.mockResolvedValue({ bindings: [] });
    mocked.listACL.mockResolvedValue({ acl: [] } as never);
  });

  afterEach(() => {
    element?.remove();
  });

  it("shows the node load error instead of clearing it with the overview load", async () => {
    mocked.listNodes.mockRejectedValue(new Error("server unreachable"));

    element = await fixture<MatterBindingPanel>(html`
      <matter-binding-helper-panel .hass=${createMockHass()}></matter-binding-helper-panel>
    `);
    await settle(element);

    const error = queryShadow(element, ".error");
    expect(error?.textContent).toContain("Failed to load nodes");
    expect(error?.textContent).toContain("server unreachable");
  });

  it("keeps the repair-groups result message after reloading the overview", async () => {
    const switchNode = createNode({
      nodeId: 1,
      endpoints: [createEndpoint({ id: 1, hasBindingCluster: true })],
    });
    mocked.listNodes.mockResolvedValue({ nodes: [switchNode] });
    mocked.listBindings.mockResolvedValue({
      bindings: [
        {
          ...createBinding({ nodeId: 1, endpointId: 1 }),
          target_node_id: null,
          target_endpoint_id: null,
          target_group_id: 5,
        },
      ],
    });
    mocked.repairGroupBindings.mockResolvedValue({
      total: 1,
      succeeded: 1,
    } as never);

    element = await fixture<MatterBindingPanel>(html`
      <matter-binding-helper-panel .hass=${createMockHass()}></matter-binding-helper-panel>
    `);
    await settle(element);

    await (
      element as unknown as { _handleRepairGroups(): Promise<void> }
    )._handleRepairGroups();
    await settle(element);

    expect(mocked.repairGroupBindings).toHaveBeenCalledWith(
      expect.anything(),
      1,
      1
    );
    expect(queryShadow(element, ".error")?.textContent).toContain(
      "Repaired 1 groupcast binding(s)."
    );
  });
});
