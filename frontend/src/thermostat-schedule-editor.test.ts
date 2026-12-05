/**
 * ThermostatScheduleEditor: the element is reused by Lit when the panel switches
 * between thermostats, so it must reload (and drop stale data) when the
 * node/endpoint change.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fixture, html } from "@open-wc/testing";
import { createMockHass, createNode, createEndpoint } from "./test-utils";
import type {
  GetScheduleResponse,
  MatterNode,
  ScheduleTransition,
  WeeklySchedule,
} from "./types";

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return Object.fromEntries(Object.keys(actual).map((k) => [k, vi.fn()]));
});

import * as api from "./api";
import "./thermostat-schedule-editor";
import type { ThermostatScheduleEditor } from "./thermostat-schedule-editor";

const mocked = vi.mocked(api);

interface EditorInternals {
  _schedule: WeeklySchedule | null;
  _transitions: ScheduleTransition[];
  _hasChanges: boolean;
}

function schedule(heat: number): GetScheduleResponse {
  return {
    schedule: {
      day_of_week: 0b0111110,
      day_names: ["monday", "tuesday", "wednesday", "thursday", "friday"],
      mode: 1,
      mode_names: ["heat"],
      transitions: [{ transition_time: 360, heat_setpoint: heat, cool_setpoint: null }],
    },
  };
}

function thermostat(nodeId: number): MatterNode {
  return createNode({
    nodeId,
    endpoints: [createEndpoint({ id: 1, serverClusters: [0x0201] })],
  });
}

async function settle(el: HTMLElement): Promise<void> {
  for (let i = 0; i < 5; i++) {
    await new Promise((r) => setTimeout(r, 0));
    await (el as unknown as { updateComplete: Promise<unknown> }).updateComplete;
  }
}

describe("ThermostatScheduleEditor device switching", () => {
  let element: ThermostatScheduleEditor;

  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    element?.remove();
  });

  async function mount(node: MatterNode): Promise<ThermostatScheduleEditor> {
    const el = await fixture<ThermostatScheduleEditor>(html`
      <thermostat-schedule-editor
        .hass=${createMockHass()}
        .node=${node}
        .endpoint=${node.endpoints[0]}
      ></thermostat-schedule-editor>
    `);
    await settle(el);
    return el;
  }

  it("reloads the schedule when switched to another thermostat", async () => {
    mocked.getThermostatSchedule.mockImplementation(async (_h, nodeId) =>
      schedule(nodeId === 1 ? 21 : 18)
    );
    const a = thermostat(1);
    const b = thermostat(2);
    element = await mount(a);
    expect((element as unknown as EditorInternals)._transitions[0].heat_setpoint).toBe(21);

    element.node = b;
    element.endpoint = b.endpoints[0];
    await settle(element);

    expect(mocked.getThermostatSchedule).toHaveBeenLastCalledWith(expect.anything(), 2, 1);
    expect((element as unknown as EditorInternals)._transitions[0].heat_setpoint).toBe(18);
  });

  it("clears the previous thermostat's schedule when the new one has none", async () => {
    mocked.getThermostatSchedule.mockImplementation(async (_h, nodeId) =>
      nodeId === 1 ? schedule(21) : ({ schedule: null } as unknown as GetScheduleResponse)
    );
    const a = thermostat(1);
    const b = thermostat(2);
    element = await mount(a);

    element.node = b;
    element.endpoint = b.endpoints[0];
    await settle(element);

    const internals = element as unknown as EditorInternals;
    expect(internals._schedule).toBeNull();
    expect(internals._transitions).toEqual([]);
    expect(internals._hasChanges).toBe(false);
  });

  it("ignores a stale response from the previously selected thermostat", async () => {
    let resolveA!: (r: GetScheduleResponse) => void;
    mocked.getThermostatSchedule.mockImplementation((_h, nodeId) =>
      nodeId === 1
        ? new Promise<GetScheduleResponse>((r) => (resolveA = r))
        : Promise.resolve(schedule(18))
    );
    const a = thermostat(1);
    const b = thermostat(2);
    element = await mount(a);

    element.node = b;
    element.endpoint = b.endpoints[0];
    await settle(element);

    resolveA(schedule(21));
    await settle(element);

    expect((element as unknown as EditorInternals)._transitions[0].heat_setpoint).toBe(18);
  });

  it("does not reload when the same device is re-passed as a new object", async () => {
    mocked.getThermostatSchedule.mockResolvedValue(schedule(21));
    const a = thermostat(1);
    element = await mount(a);
    expect(mocked.getThermostatSchedule).toHaveBeenCalledTimes(1);

    const a2 = thermostat(1);
    element.node = a2;
    element.endpoint = a2.endpoints[0];
    await settle(element);

    expect(mocked.getThermostatSchedule).toHaveBeenCalledTimes(1);
  });
});
