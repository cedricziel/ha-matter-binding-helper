/**
 * Node display-name logic.
 *
 * Resolves a human-friendly label for a Matter node, used wherever the UI
 * would otherwise show a bare node id (group members, ACL subjects, ...).
 */

import type { MatterNode } from "./types";

function clean(value: string | null | undefined): string | null {
  const trimmed = value?.trim();
  return trimmed ? trimmed : null;
}

/**
 * Get a display name for a node.
 *
 * Preference order:
 *   1. `node.name` (the backend already prefers the HA device name here)
 *   2. BasicInformation NodeLabel (0/0x0028/0x0005)
 *   3. BasicInformation ProductName
 *   4. "Node <id>"
 *
 * The backend falls back to the literal "Node <id>" for `name` when it knows
 * nothing better, so that value is treated as unset to let the node label or
 * product name win.
 */
export function getNodeDisplayName(
  node: MatterNode | undefined | null,
  nodeId: number
): string {
  const fallback = `Node ${nodeId}`;
  if (!node) return fallback;
  const name = clean(node.name);
  if (name && name !== fallback) return name;
  return (
    clean(node.device_info?.node_label) ??
    clean(node.device_info?.product_name) ??
    fallback
  );
}

/** Look up a node by id and return its display name. */
export function getNodeDisplayNameById(
  nodes: MatterNode[],
  nodeId: number
): string {
  return getNodeDisplayName(
    nodes.find((n) => n.node_id === nodeId),
    nodeId
  );
}
