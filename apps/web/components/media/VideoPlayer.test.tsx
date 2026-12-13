import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import VideoPlayer from "./VideoPlayer";

vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));

beforeEach(() => {
  // jsdom has no media stack: play() must be stubbed, not skipped.
  vi.spyOn(window.HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  vi.spyOn(window.HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function video(container: HTMLElement): HTMLVideoElement {
  const el = container.querySelector("video");
  if (!el) throw new Error("no video element");
  return el;
}

describe("VideoPlayer", () => {
  it("plays and pauses from the real buttons", () => {
    const { container } = render(<VideoPlayer src="https://cdn/1.mp4" />);

    fireEvent.click(screen.getAllByRole("button", { name: "Play" })[0]);
    expect(video(container).play).toHaveBeenCalled();

    // jsdom has no media stack: the element reports playback itself, and
    // `paused` is stubbed because the toggle asks the element, not React state.
    const el = video(container);
    fireEvent.play(el);
    Object.defineProperty(el, "paused", { configurable: true, get: () => false });
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(el.pause).toHaveBeenCalled();
  });

  it("has a seek bar and a clock", () => {
    render(<VideoPlayer src="https://cdn/1.mp4" />);

    const seek = screen.getByRole("slider", { name: "Seek" });
    expect(seek).toHaveAttribute("type", "range");
    // Elapsed and total both start at zero.
    expect(screen.getAllByText("0:00")).toHaveLength(2);
  });

  it("steps the volume up and down and mutes", () => {
    const { container } = render(<VideoPlayer src="https://cdn/1.mp4" />);
    const el = video(container);

    fireEvent.click(screen.getByRole("button", { name: "Decrease volume" }));
    expect(el.volume).toBeCloseTo(0.9, 5);

    fireEvent.click(screen.getByRole("button", { name: "Increase volume" }));
    expect(el.volume).toBeCloseTo(1, 5);

    fireEvent.click(screen.getByRole("button", { name: "Mute" }));
    expect(el.muted).toBe(true);
    expect(screen.getByRole("button", { name: "Unmute" })).toBeInTheDocument();
  });
});
