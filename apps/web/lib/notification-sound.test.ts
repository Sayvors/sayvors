import { beforeEach, describe, expect, it, vi } from "vitest";

let starts = 0;

class FakeOscillator {
  type = "";
  frequency = { value: 0 };
  connect() {
    return this;
  }
  start() {
    starts += 1;
  }
  stop() {}
}

class FakeGain {
  gain = {
    setValueAtTime: () => {},
    exponentialRampToValueAtTime: () => {},
  };
  connect() {
    return this;
  }
}

class FakeAudioContext {
  currentTime = 0;
  state: AudioContextState = "running";
  destination = {};
  createOscillator() {
    return new FakeOscillator();
  }
  createGain() {
    return new FakeGain();
  }
  resume() {
    this.state = "running";
    return Promise.resolve();
  }
}

let visibility: DocumentVisibilityState = "visible";

function setVisibility(value: DocumentVisibilityState) {
  visibility = value;
}

async function fresh() {
  vi.resetModules();
  return import("./notification-sound");
}

beforeEach(() => {
  starts = 0;
  setVisibility("visible");
  window.localStorage.clear();
  (window as unknown as { AudioContext: unknown }).AudioContext = FakeAudioContext;
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => visibility,
  });
});

describe("playNotificationSound", () => {
  it("plays one two-note chime when visible", async () => {
    const { playNotificationSound } = await fresh();
    playNotificationSound();
    expect(starts).toBe(2);
  });

  it("stays silent while the tab is hidden", async () => {
    setVisibility("hidden");
    const { playNotificationSound } = await fresh();
    playNotificationSound();
    expect(starts).toBe(0);
  });

  it("respects the mute preference", async () => {
    window.localStorage.setItem("sayvors.notif.sound", "off");
    const { playNotificationSound } = await fresh();
    playNotificationSound();
    expect(starts).toBe(0);
  });

  it("collapses a burst into one chime", async () => {
    const { playNotificationSound } = await fresh();
    playNotificationSound();
    playNotificationSound();
    playNotificationSound();
    expect(starts).toBe(2);
  });
});
