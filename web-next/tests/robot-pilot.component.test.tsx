import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { RobotPilot, type RobotPilotProps } from "../components/robot-pilot/robot-pilot";

afterEach(cleanup);

function fixture() {
  const calls: Array<[number, number] | string> = [];
  const props: RobotPilotProps = {
    title: "Test", connected: true, battery: 62, status: "Ready", headerActions: "Refresh",
    tabs: ["pilot", "other", "state", "settings"].map(id => ({ id, label: id, icon: null })),
    activeTab: "pilot", onTab: id => calls.push(id), camera: <video data-testid="feed" />,
    joystickEnabled: true, onStick: (x, y) => calls.push([x, y]),
    arrows: "D-pad", onStop: () => calls.push("stop"), adjustment: "-", actions: "+",
    children: <input defaultValue="test" />,
  };
  const view = render(<RobotPilot {...props} />);
  const update = (patch: Partial<RobotPilotProps>) => view.rerender(<RobotPilot {...props} {...patch} />);
  const stick = screen.getByRole("button", { name: /Joystick ·/ });
  stick.setPointerCapture = () => {};
  stick.getBoundingClientRect = () => ({ top: 0, left: 0, width: 200, height: 200 }) as DOMRect;
  const pointer = (type: string, x = 100, y = 0, pointerId = 1, buttons = 1) => {
    const event = new MouseEvent(type, { bubbles: true, clientX: x, clientY: y, buttons });
    fireEvent(stick, Object.assign(event, { pointerId, isPrimary: true }));
  };
  return { calls, update, stick, pointer, unmount: view.unmount };
}

describe("RobotPilot", () => {
  it("limits the radial vector, ignores other fingers and releases only the captured pointer", () => {
    const { pointer, calls } = fixture();
    pointer("pointerdown");
    pointer("pointerdown", 0, 100, 8);
    pointer("pointerup", 100, 0, 8);
    pointer("pointermove", 200, 200);
    pointer("pointermove", 102, 98);
    pointer("pointerup");
    pointer("lostpointercapture");
    const diagonal = Math.SQRT1_2 * 2 / 3;
    assert.deepEqual(calls[0], [0, 2/3]);
    const [x, y] = calls[1] as number[];
    assert.ok(Math.abs(x - diagonal) < 1e-10 && Math.abs(y + diagonal) < 1e-10);
    assert.deepEqual(calls.slice(2), [[0, 0]]);
  });

  it("offers STOP during movement and does not resume a retired gesture", () => {
    const { pointer, calls, stick } = fixture();
    assert.match(stick.getAttribute("aria-label") ?? "", /STOP/);
    pointer("pointerdown");
    const stop = screen.getByRole("button", { name: /^STOP/ });
    fireEvent.pointerDown(stop);
    fireEvent.click(stop);
    pointer("pointermove", 100, 0);
    pointer("pointerup");
    assert.deepEqual(calls, [[0, 2/3], [0, 0], "stop"]);
    assert.equal(screen.queryByRole("button", { name: /^STOP/ }), null);
  });

  it("uses a tap on the resting knob for STOP, without starting a drive", () => {
    const { pointer, calls, stick } = fixture();
    pointer("pointerdown", 120, 110);
    pointer("pointerup", 120, 110);
    fireEvent.click(stick, { detail: 1 });
    pointer("pointerdown", 100, 100);
    pointer("pointercancel");
    fireEvent.click(stick, { detail: 0 });
    assert.deepEqual(calls, ["stop", "stop"]);
  });

  it("drags from the centre without a premature STOP and retires the gesture on return", () => {
    const { pointer, calls } = fixture();
    pointer("pointerdown", 100, 100);
    pointer("pointermove", 100, 90);
    pointer("pointermove", 100, 0);
    pointer("pointermove", 100, 100);
    pointer("pointermove", 100, 200);
    pointer("pointerup");
    assert.deepEqual(calls, [[0, 2/3], [0, 0]]);
  });

  it("starts gently on a short drag from the centre", () => {
    const { pointer, calls } = fixture();
    pointer("pointerdown", 100, 100);
    pointer("pointermove", 100, 80);
    pointer("pointerup");
    const [, speed] = calls[0] as number[];
    assert.ok(speed > 0 && speed < 0.15);
    assert.deepEqual(calls.slice(1), [[0, 0]]);
  });

  it("respects STOP availability when the centre is tapped", () => {
    const { pointer, calls, update } = fixture();
    update({ stopDisabled: true });
    pointer("pointerdown", 100, 100);
    pointer("pointerup", 100, 100);
    assert.deepEqual(calls, []);
  });

  for (const reason of ["pointercancel", "lostpointercapture", "blur", "pagehide", "disabled", "buttons", "unmount"]) {
    it("retires the gesture on " + reason, () => {
      const { pointer, calls, update, unmount } = fixture();
      pointer("pointerdown");
      if (reason === "blur" || reason === "pagehide") fireEvent(window, new Event(reason));
      else if (reason === "disabled") {
        update({ joystickEnabled: false, joystickHint: "offline" });
        assert.ok(screen.getByText("offline"));
        update({ joystickEnabled: true });
      } else if (reason === "buttons") pointer("pointermove", 100, 0, 1, 0);
      else if (reason === "unmount") unmount();
      else pointer(reason);
      pointer("pointermove");
      assert.deepEqual(calls, [[0, 2/3], [0, 0]]);
    });
  }

  it("stops before switching modes and preserves the camera and advanced controls", () => {
    const { pointer, calls, update } = fixture();
    const camera = screen.getByTestId("feed");
    pointer("pointerdown");
    fireEvent.click(screen.getByText("other"));
    update({ activeTab: "other", showCamera: true, battery: null });
    assert.equal(screen.getByTestId("feed"), camera);
    assert.ok(screen.getAllByText("—").length > 0);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "draft" } });
    fireEvent.click(screen.getByRole("button", { name: /^STOP/ }));
    update({ activeTab: "pilot" });
    fireEvent.click(screen.getByTitle("Strzałki"));
    assert.ok(screen.getByText("D-pad"));
    assert.equal(screen.getByDisplayValue("draft").closest("[hidden]") !== null, true);
    assert.deepEqual(calls, [[0, 2/3], [0, 0], "other", "stop"]);
  });

  it("keeps the single centre STOP when drive is locked and preserves arrow and tab fallbacks", () => {
    const { update, stick, calls, pointer } = fixture();
    assert.equal(screen.queryByRole("button", { name: /^STOP/ }), null);
    fireEvent.click(stick, { detail: 0 });
    assert.deepEqual(calls, ["stop"]);
    update({ joystickEnabled: false });
    assert.equal(screen.queryByRole("button", { name: /^STOP/ }), null);
    assert.equal(stick.querySelector(".rp-center")?.textContent, "STOP");
    assert.equal((stick as HTMLButtonElement).disabled, false);
    pointer("pointerdown", 100, 100);
    pointer("pointerup", 100, 100);
    pointer("pointerdown", 100, 0);
    pointer("pointerup", 100, 0);
    pointer("pointerdown", 100, 100);
    pointer("pointermove", 100, 0);
    pointer("pointerup", 100, 0);
    fireEvent.keyDown(stick, { key: "ArrowUp" });
    fireEvent.keyUp(stick, { key: "ArrowUp" });
    assert.deepEqual(calls, ["stop", "stop"]);
    update({ joystickEnabled: false, stopDisabled: true });
    assert.equal((stick as HTMLButtonElement).disabled, true);
    assert.equal(stick.querySelector(".rp-center")?.textContent, "STOP");
    assert.equal(screen.queryByRole("button", { name: /^STOP/ }), null);
    fireEvent.click(stick, { detail: 0 });
    assert.deepEqual(calls, ["stop", "stop"]);
    update({ joystickEnabled: true });
    fireEvent.click(screen.getByTitle("Strzałki"));
    assert.ok(screen.getByRole("button", { name: /^STOP/ }));
    update({ arrowsHaveStop: true });
    assert.equal(screen.queryByRole("button", { name: /^STOP/ }), null);
    update({ arrowsHaveStop: true, joystickEnabled: false });
    assert.equal(screen.queryByRole("button", { name: /^STOP/ }), null);
    update({ arrowsHaveStop: false, joystickEnabled: false });
    assert.ok(screen.getByRole("button", { name: /^STOP/ }));
    update({ activeTab: "other" });
    assert.ok(screen.getByRole("button", { name: /^STOP/ }));
  });

  it("shows battery states in the camera slot and sticky header without inventing a measurement", () => {
    const { update } = fixture();
    const props = { camera: (overlay: React.ReactNode) => <div data-testid="camera-frame">{overlay}</div> };
    update(props);
    const frame = screen.getByTestId("camera-frame");
    const overlay = () => frame.querySelector("[data-robot-battery]") as HTMLElement;
    assert.equal(overlay().dataset.batteryState, "fresh");
    assert.equal(overlay().textContent, "62%");
    update({ ...props, battery: 20 });
    assert.equal(overlay().dataset.batteryState, "low");
    update({ ...props, battery: 10 });
    assert.equal(overlay().dataset.batteryState, "critical");
    update({ ...props, battery: 15, batteryStatus: { charging: true } });
    assert.equal(overlay().dataset.batteryState, "charging");
    update({ ...props, battery: 15, batteryStatus: { stale: true, charging: true } });
    assert.equal(overlay().dataset.batteryState, "stale");
    assert.match(overlay().textContent ?? "", /15%.*nieaktualne/);
    update({ ...props, battery: Number.NaN });
    assert.equal(overlay().dataset.batteryState, "missing");
    assert.equal(overlay().textContent, "—");
    assert.equal(overlay().getAttribute("role"), "img");
    assert.match(overlay().getAttribute("aria-label") ?? "", /brak danych/);
    update({ ...props, battery: null });
    assert.equal(overlay().dataset.batteryState, "missing");
    assert.equal(overlay().textContent, "—");
    update({ ...props, battery: 35, batteryThresholds: { low: 40, critical: 30 }, activeTab: "other" });
    assert.equal(overlay().dataset.batteryState, "low");
    const headerBattery = document.querySelector(".rp-head [data-robot-battery]") as HTMLElement;
    assert.equal(headerBattery.dataset.batteryState, "low");
    assert.match(headerBattery.textContent ?? "", /35%/);
  });

  it("does not resume after STOP or Escape until a fresh gesture", () => {
    const { pointer, calls, stick } = fixture();
    fireEvent.click(screen.getByText("Szybko"));
    pointer("pointerdown");
    fireEvent.click(stick, { detail: 0 });
    pointer("pointermove", 0, 100);
    fireEvent.click(screen.getByText("Wolno"));
    fireEvent.keyDown(stick, { key: "ArrowLeft" });
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.keyDown(stick, { key: "ArrowLeft", repeat: true });
    fireEvent.keyUp(stick, { key: "ArrowLeft" });
    fireEvent.keyDown(stick, { key: "ArrowDown" });
    fireEvent.keyUp(stick, { key: "ArrowDown" });
    assert.deepEqual(calls, [[0, 1], [0, 0], "stop", [-1/3, 0], [0, 0], "stop", [0, -1/3], [0, 0]]);
  });
});
