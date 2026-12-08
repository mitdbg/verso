// @vitest-environment jsdom
import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { MapCredits } from "./MapCredits";

afterEach(cleanup);
it("keeps historical attribution linked and includes terrain when enabled", () => {
  const { rerender } = render(<MapCredits mode="historical" />);
  expect(screen.getByRole("link", { name: "OpenStreetMap contributors" })).toHaveAttribute("href", "https://www.openstreetmap.org/copyright");
  expect(screen.getByRole("link", { name: "OpenMapTiles" })).toBeVisible();
  expect(screen.queryByRole("link", { name: "Terrain Tiles on AWS" })).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Natural Earth" })).toBeVisible();
  rerender(<MapCredits mode="historical" relief />);
  expect(screen.getByRole("link", { name: "Terrain Tiles on AWS" })).toBeVisible();
  expect(screen.getByText(/SRTM, GMTED2010/)).toBeVisible();
});
it("changes attribution with the active provider", () => {
  const { rerender } = render(<MapCredits mode="satellite" />);
  expect(screen.getByRole("link", { name: "EOX Sentinel-2 cloudless" })).toBeVisible();
  expect(screen.getByText(/Modified Copernicus Sentinel data 2016–17/)).toBeVisible();
  expect(screen.queryByRole("link", { name: "OpenMapTiles" })).not.toBeInTheDocument();
  rerender(<MapCredits mode="topographic" />);
  expect(screen.getByRole("link", { name: "OpenTopoMap" })).toBeVisible();
  expect(screen.getByRole("link", { name: "CC BY-SA" })).toBeVisible();
  expect(screen.queryByRole("link", { name: "EOX Sentinel-2 cloudless" })).not.toBeInTheDocument();
});
