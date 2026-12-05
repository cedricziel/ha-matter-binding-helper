/**
 * A create that succeeded on the device but whose group provisioning failed
 * comes back as success with a `warning`; the progress UI must show it as a
 * failed provisioning step instead of reporting full success.
 */

import { describe, it, expect } from "vitest";
import "./matter-binding-panel";
import { createEndpoint, createMockHass, createNode } from "./test-utils";
import type { OperationProgressState } from "./types";

type PanelInternals = {
  hass: unknown;
  _selectedSourceNode: unknown;
  _selectedSourceEndpoint: unknown;
  _operationProgress: OperationProgressState | null;
  _createGroupBinding(groupId: number, clusterId: number | null): Promise<void>;
};

async function createGroupBinding(response: object) {
  const panel = document.createElement(
    "matter-binding-helper-panel"
  ) as unknown as PanelInternals;
  panel.hass = createMockHass({ callWSResponse: response });
  panel._selectedSourceNode = createNode({ nodeId: 4 });
  panel._selectedSourceEndpoint = createEndpoint();
  await panel._createGroupBinding(0x10, 0x0006);
  return panel._operationProgress!;
}

describe("_createGroupBinding", () => {
  it("shows a provisioning warning as a failed step", async () => {
    const warning = "Binding created, but group provisioning failed: no key";
    const progress = await createGroupBinding({
      success: true,
      verified: false,
      message: "Binding written",
      warning,
    });

    expect(progress.completed).toBe(true);
    expect(progress.steps[0].status).toBe("success");
    expect(progress.steps[1].status).toBe("error");
    expect(progress.steps[1].message).toBe(warning);
  });

  it("marks provisioning successful without a warning", async () => {
    const progress = await createGroupBinding({
      success: true,
      verified: false,
      message: "Binding written",
      warning: null,
    });

    expect(progress.steps.map((s) => s.status)).toEqual(["success", "success"]);
  });
});
