/**
 * ACL (Access Control List) logic for binding wizard
 *
 * Provides helper functions for determining recommended ACL privilege levels
 * based on cluster type.
 */

import {
  ACL_PRIVILEGE_OPERATE,
  CLUSTER_ON_OFF,
  CLUSTER_LEVEL_CONTROL,
  CLUSTER_COLOR_CONTROL,
  CLUSTER_THERMOSTAT,
  CLUSTER_SCENES,
} from "./types";
import type { ACLEntry, MatterGroup, MatterNode } from "./types";
import { getNodeDisplayNameById } from "./node-name-logic";

// Door Lock cluster ID
const CLUSTER_DOOR_LOCK = 0x0101;

// Re-export privilege constants for convenience
export { ACL_PRIVILEGE_VIEW, ACL_PRIVILEGE_OPERATE, ACL_PRIVILEGE_MANAGE } from "./types";

/**
 * Maps cluster IDs to recommended ACL privilege levels.
 * Most control clusters require OPERATE privilege.
 */
export const CLUSTER_PRIVILEGE_MAP: Record<number, number> = {
  [CLUSTER_ON_OFF]: ACL_PRIVILEGE_OPERATE,
  [CLUSTER_LEVEL_CONTROL]: ACL_PRIVILEGE_OPERATE,
  [CLUSTER_COLOR_CONTROL]: ACL_PRIVILEGE_OPERATE,
  [CLUSTER_THERMOSTAT]: ACL_PRIVILEGE_OPERATE,
  [CLUSTER_SCENES]: ACL_PRIVILEGE_OPERATE,
  [CLUSTER_DOOR_LOCK]: ACL_PRIVILEGE_OPERATE,
};

/**
 * Default privilege level for clusters not in the map.
 */
export const DEFAULT_CLUSTER_PRIVILEGE = ACL_PRIVILEGE_OPERATE;

/**
 * Get the recommended ACL privilege level for a given cluster.
 *
 * @param clusterId - The Matter cluster ID
 * @returns The recommended privilege level (defaults to OPERATE)
 */
export function getRecommendedPrivilege(clusterId: number | null): number {
  // A wildcard binding (null = any cluster) needs Operate like bound clusters.
  if (clusterId === null) return DEFAULT_CLUSTER_PRIVILEGE;
  return CLUSTER_PRIVILEGE_MAP[clusterId] ?? DEFAULT_CLUSTER_PRIVILEGE;
}

/**
 * Privilege options for the wizard UI.
 */
export interface PrivilegeOption {
  value: number;
  label: string;
  description: string;
}

/**
 * Available privilege options for the binding wizard.
 * Note: VIEW is included for read-only sensor bindings,
 * OPERATE for most control scenarios.
 */
export const PRIVILEGE_OPTIONS: PrivilegeOption[] = [
  {
    value: 1, // ACL_PRIVILEGE_VIEW
    label: "View",
    description: "Read-only access to device state",
  },
  {
    value: 3, // ACL_PRIVILEGE_OPERATE
    label: "Operate",
    description: "Control the device (on/off, level, etc.)",
  },
  {
    value: 4, // ACL_PRIVILEGE_MANAGE
    label: "Manage",
    description: "Configure device settings",
  },
];

// ACL AuthMode values (Matter AccessControl cluster, AuthModeEnum)
export const ACL_AUTH_MODE_PASE = 1;
export const ACL_AUTH_MODE_CASE = 2;
export const ACL_AUTH_MODE_GROUP = 3;

/** A resolved ACL subject for display. */
export interface AclSubjectDisplay {
  kind: "node" | "group" | "other";
  id: number;
  /** Primary label (device or group name) */
  label: string;
}

/**
 * Resolve an ACL subject for display.
 *
 * The meaning of a subject depends on the entry's auth mode: for CASE entries
 * it is a node id, for Group entries it is a *group* id. Resolving a group
 * subject against the node list would show e.g. group 5 as node 5 (#347).
 */
export function resolveAclSubject(
  subjectId: number,
  authMode: number,
  nodes: MatterNode[],
  groups: MatterGroup[]
): AclSubjectDisplay {
  if (authMode === ACL_AUTH_MODE_GROUP) {
    const group = groups.find((g) => g.group_id === subjectId);
    const name = group?.name?.trim();
    return {
      kind: "group",
      id: subjectId,
      label: name ? name : `Group ${subjectId}`,
    };
  }
  if (authMode === ACL_AUTH_MODE_CASE) {
    return {
      kind: "node",
      id: subjectId,
      label: getNodeDisplayNameById(nodes, subjectId),
    };
  }
  return { kind: "other", id: subjectId, label: `Subject ${subjectId}` };
}

/** Format an ACL subject as a single string, e.g. "Kitchen Light (5)". */
export function formatAclSubject(
  subjectId: number,
  authMode: number,
  nodes: MatterNode[],
  groups: MatterGroup[]
): string {
  const subject = resolveAclSubject(subjectId, authMode, nodes, groups);
  if (subject.kind === "group") {
    return subject.label === `Group ${subjectId}`
      ? subject.label
      : `${subject.label} (Group ${subjectId})`;
  }
  if (subject.kind === "node") {
    return subject.label === `Node ${subjectId}`
      ? subject.label
      : `${subject.label} (${subjectId})`;
  }
  return subject.label;
}

/** Minimal ACL entry shape needed for permission checks. */
type AclEntryLike = Pick<ACLEntry, "auth_mode" | "privilege" | "subjects">;

/**
 * Whether an ACL entry grants `nodeId` at least `minPrivilege`.
 *
 * Only CASE entries name nodes; Group entries list group ids, so a group
 * entry with subject 5 must never count as a grant for node 5. An empty
 * subject list on a CASE entry means "any CASE-authenticated node".
 */
export function aclEntryGrantsNode(
  entry: AclEntryLike,
  nodeId: number,
  minPrivilege: number = ACL_PRIVILEGE_OPERATE
): boolean {
  if (entry.auth_mode !== ACL_AUTH_MODE_CASE) return false;
  if (entry.privilege < minPrivilege) return false;
  const subjects = entry.subjects ?? [];
  return subjects.length === 0 || subjects.includes(nodeId);
}
