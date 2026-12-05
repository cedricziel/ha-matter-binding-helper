/**
 * Panel delete flow: the backend delete_binding already cleans up the ACL
 * grant of exactly the deleted binding, so the panel must not issue its own
 * (broader) remove_acl call afterwards.
 */

import { describe, it, expect, vi } from "vitest";
import "./matter-binding-panel";
import { createBindingWithContext, createMockHass } from "./test-utils";
import type { Binding, OperationProgressState } from "./types";

type PanelInternals = HTMLElement & {
  hass: unknown;
  _pendingDeleteBinding: unknown;
  _operationProgress: OperationProgressState | null;
  _targetACLCache: Map<number, unknown>;
  _confirmDeleteBinding(): Promise<void>;
};

function wsTypes(hass: ReturnType<typeof createMockHass>): string[] {
  return vi.mocked(hass.callWS).mock.calls.map((c) => (c[0] as { type: string }).type);
}

async function confirmDelete(binding: Binding) {
  const hass = createMockHass({
    callWSResponse: { success: true, verified: true, message: "deleted" },
  });
  const panel = document.createElement(
    "matter-binding-helper-panel"
  ) as unknown as PanelInternals;
  panel.hass = hass;
  panel._targetACLCache = new Map([[2, { entries: [] }]]);
  panel._pendingDeleteBinding = createBindingWithContext({ binding });
  await panel._confirmDeleteBinding();
  return { hass, panel };
}

const WILDCARD: Binding = {
  node_id: 1,
  endpoint_id: 1,
  cluster_id: null,
  target_node_id: 2,
  target_endpoint_id: 1,
  target_group_id: null,
};

describe("_confirmDeleteBinding", () => {
  it("relies on the backend ACL cleanup and never calls remove_acl", async () => {
    const { hass } = await confirmDelete({ ...WILDCARD, cluster_id: 0x0006 });

    expect(wsTypes(hass)).toEqual(["matter_binding_helper/delete_binding"]);
  });

  it("does not remove ACLs client-side for a wildcard binding", async () => {
    const { hass } = await confirmDelete(WILDCARD);

    expect(wsTypes(hass)).not.toContain("matter_binding_helper/remove_acl");
  });

  it("shows a single completed step and invalidates the target ACL cache", async () => {
    const { panel } = await confirmDelete(WILDCARD);

    const progress = panel._operationProgress!;
    expect(progress.completed).toBe(true);
    expect(progress.steps.map((s) => s.status)).toEqual(["success"]);
    expect(panel._targetACLCache.has(2)).toBe(false);
  });
});
