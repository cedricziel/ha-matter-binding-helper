/**
 * Tests for node display-name logic
 */

import { describe, it, expect } from "vitest";
import { getNodeDisplayName, getNodeDisplayNameById } from "./node-name-logic";
import { createDeviceInfo, createNode } from "./test-utils";

describe("getNodeDisplayName", () => {
  it("prefers the node name (HA device name)", () => {
    const node = createNode({
      nodeId: 3,
      name: "Hallway Switch",
      deviceInfo: createDeviceInfo({ nodeLabel: "Label", productName: "Prod" }),
    });
    expect(getNodeDisplayName(node, 3)).toBe("Hallway Switch");
  });

  it("falls back to node label when name is the generic placeholder", () => {
    const node = createNode({
      nodeId: 3,
      name: "Node 3",
      deviceInfo: createDeviceInfo({ nodeLabel: "  Desk Lamp ", productName: "Prod" }),
    });
    expect(getNodeDisplayName(node, 3)).toBe("Desk Lamp");
  });

  it("falls back to product name when no label is set", () => {
    const node = createNode({
      nodeId: 3,
      name: "",
      deviceInfo: createDeviceInfo({ nodeLabel: null, productName: "Smart Plug" }),
    });
    expect(getNodeDisplayName(node, 3)).toBe("Smart Plug");
  });

  it("falls back to Node <id> when nothing is known", () => {
    const node = createNode({
      nodeId: 3,
      name: "",
      deviceInfo: createDeviceInfo({ nodeLabel: "", productName: "" }),
    });
    expect(getNodeDisplayName(node, 3)).toBe("Node 3");
    expect(getNodeDisplayName(undefined, 7)).toBe("Node 7");
  });

  it("looks nodes up by id", () => {
    const nodes = [createNode({ nodeId: 5, name: "Basement Switch" })];
    expect(getNodeDisplayNameById(nodes, 5)).toBe("Basement Switch");
    expect(getNodeDisplayNameById(nodes, 6)).toBe("Node 6");
  });
});
