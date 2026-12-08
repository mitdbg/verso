// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { SearchBox } from "./SearchBox";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

const lookup = {
  generation: "g", query: "iliad", places: [],
  works: [{ id: "work:greekLit:tlg0012.tlg001", title: "Iliad", author_id: "author:greekLit:tlg0012", author: "Homer", counts: { papyri: 1467 } }],
  authors: [], periods: [],
};

it("offers quick matches as a listbox and opens the chosen work", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(lookup), { status: 200 })));
  const onPick = vi.fn();
  render(<SearchBox initial="" onPick={onPick} />);
  const input = screen.getByRole("combobox");
  fireEvent.focus(input);
  fireEvent.change(input, { target: { value: "iliad" } });
  await act(async () => { await vi.advanceTimersByTimeAsync(200); });
  const option = screen.getByRole("option", { name: /Iliad/ });
  expect(option).toHaveTextContent("Homer · 1,467 papyri");
  fireEvent.keyDown(input, { key: "ArrowDown" });
  expect(input).toHaveAttribute("aria-activedescendant", option.id);
  fireEvent.submit(input.closest("form")!);
  expect(onPick).toHaveBeenCalledWith({ kind: "record", id: "work:greekLit:tlg0012.tlg001" });
});

it("runs a full search on Enter when nothing is chosen", () => {
  vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
  const onPick = vi.fn();
  render(<SearchBox initial="" onPick={onPick} />);
  const input = screen.getByRole("combobox");
  fireEvent.change(input, { target: { value: "Oxyrhynchus" } });
  fireEvent.submit(input.closest("form")!);
  expect(onPick).toHaveBeenCalledWith({ kind: "search", q: "Oxyrhynchus" });
});
