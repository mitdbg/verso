// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { Histogram, binLabel, selection } from "./Histogram";
import type { Timeline } from "./api";

afterEach(cleanup);

/** Six centuries from 300 BCE; the service sends every bin of the shared axis, empty ones too. */
const data: Timeline = {
  width: 100, start: -300, end: 299, rule: "overlap", dated: 30, undated: 2,
  bins: [-300, -200, -100, 0, 100, 200].map((start, i) => ({ start, end: start + 99, counts: i === 1 ? {} : { papyri: i + 1, inscriptions: i === 4 ? 3 : 0 }, total: i === 1 ? 0 : i + 1 + (i === 4 ? 3 : 0) })),
};

it("names bins the way a reader writes years, with no year 0", () => {
  expect(binLabel(-400, -301)).toBe("400–301 BCE");
  expect(binLabel(0, 99)).toBe("1–99 CE");
  expect(binLabel(100, 199)).toBe("100–199 CE");
});

it("maps a year range to the bins it overlaps", () => {
  expect(selection(data.bins, null, null)).toBeNull();
  expect(selection(data.bins, 100, 199)).toEqual([4, 4]);
  expect(selection(data.bins, -250, 50)).toEqual([0, 3]);
  expect(selection(data.bins, 150, null)).toEqual([4, 5]);
  expect(selection(data.bins, null, -150)).toEqual([0, 1]);
});

it("draws every bin of the axis, also for one record, and says how it counts", () => {
  const one: Timeline = { ...data, dated: 1, undated: 0, bins: data.bins.map((b, i) => i === 4 ? { ...b, counts: { papyri: 1 }, total: 1 } : { ...b, counts: {}, total: 0 }) };
  const { container } = render(<Histogram data={one} from={null} to={null} />);
  expect(container.querySelectorAll(".at-hist-bar")).toHaveLength(6);
  expect(screen.getByText(/counted in every century a record’s dates overlap/)).toBeInTheDocument();
});

it("sets the years from a bar, and from a handle with the arrow keys", () => {
  const onRange = vi.fn(), onClear = vi.fn();
  render(<Histogram data={data} from={100} to={199} onRange={onRange} onClear={onClear} />);
  const bar = screen.getByRole("button", { name: /^100–199 CE: 5 papyri, 3 inscriptions/ });
  expect(bar).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: /^200–101 BCE: no records/ })).toHaveAttribute("aria-disabled", "true");
  fireEvent.click(screen.getByRole("button", { name: /^200–101 BCE: no records/ }));
  expect(onRange).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /^1–99 CE/ }));   // Enter, Space or assistive technology: a click with no pointer
  expect(onRange).toHaveBeenLastCalledWith(0, 99);
  const from = screen.getByRole("slider", { name: "From year" });
  expect(from).toHaveAttribute("aria-valuenow", "100");
  fireEvent.keyDown(from, { key: "ArrowLeft" });
  expect(onRange).toHaveBeenLastCalledWith(0, 199);
  fireEvent.keyDown(screen.getByRole("slider", { name: "To year" }), { key: "ArrowRight" });
  expect(onRange).toHaveBeenLastCalledWith(100, 299);
});

it("chooses a century on a press, a range on a drag, and nothing when a handle is pressed without moving", () => {
  const onRange = vi.fn(), onClear = vi.fn();
  const { container } = render(<Histogram data={data} from={100} to={199} onRange={onRange} onClear={onClear} />);
  const track = container.querySelector(".at-hist-track") as HTMLElement;
  track.getBoundingClientRect = () => ({ left: 0, top: 0, width: 600, height: 72, right: 600, bottom: 72, x: 0, y: 0, toJSON: () => ({}) });
  track.setPointerCapture = () => {};
  const press = (type: string, clientX: number, target: Element = track) => fireEvent(target, new MouseEvent(type, { bubbles: true, clientX, button: 0 }));
  press("pointerdown", 350); press("pointerup", 350);          // the fourth bin, 1–99 CE
  expect(onRange).toHaveBeenLastCalledWith(0, 99);
  press("pointerdown", 50); press("pointermove", 250); press("pointerup", 250);   // bins one to three
  expect(onRange).toHaveBeenLastCalledWith(-300, -1);
  onRange.mockClear();
  const to = screen.getByRole("slider", { name: "To year" });
  press("pointerdown", 500, to); press("pointerup", 500);
  expect(onRange).not.toHaveBeenCalled();
  press("pointerdown", 500, to); press("pointermove", 590); press("pointerup", 590);   // drag the end to the last bin
  expect(onRange).toHaveBeenLastCalledWith(100, 299);
  press("pointerdown", 450); press("pointerup", 450);          // the chosen century again clears the years
  expect(onClear).toHaveBeenCalled();
});

it("says so when nothing is dated", () => {
  render(<Histogram data={{ ...data, dated: 0, bins: data.bins.map(b => ({ ...b, counts: {}, total: 0 })) }} from={null} to={null} />);
  expect(screen.getByText("No dated records (2 undated).")).toBeInTheDocument();
});
