import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DuplicateWarning } from "@/features/patients/duplicate-warning";
import { NAV_ITEMS, visibleNavItems } from "@/lib/navigation";

import { MockBanner } from "./mock-banner";
import { isActive, Sidebar } from "./sidebar";

vi.mock("next/navigation", () => ({ usePathname: () => "/patients/abc" }));

describe("MockBanner", () => {
  it("is hidden when no capability is mocked", () => {
    const { container } = render(<MockBanner notice={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the development-only notice", () => {
    render(<MockBanner notice="DEVELOPMENT ONLY — NOT REAL AI. One or more AI capabilities use mock providers." />);
    expect(screen.getByRole("status")).toHaveTextContent("NOT REAL AI");
  });
});

describe("Sidebar", () => {
  const all = visibleNavItems("hybrid", () => true);

  it("renders all 11 navigation items for hybrid mode", () => {
    render(<Sidebar items={all} />);
    for (const item of NAV_ITEMS) expect(screen.getByText(item.label)).toBeInTheDocument();
  });

  it("links built features and disables future ones (no fake screens)", () => {
    render(<Sidebar items={all} />);
    expect(screen.getByRole("link", { name: "Patients" })).toHaveAttribute("href", "/patients");
    expect(screen.getByRole("link", { name: "Live Translator" })).toHaveAttribute("href", "/translator"); // phase 2
    expect(screen.getByRole("link", { name: "Medical Scribe" })).toHaveAttribute("href", "/scribe"); // phase 3
    expect(screen.getByRole("link", { name: "Prescriptions" })).toHaveAttribute("href", "/prescriptions"); // phase 4
    expect(screen.getByRole("link", { name: "Discharge Summaries" })).toHaveAttribute("href", "/discharge");
    expect(screen.getByRole("link", { name: "EHR Integrations" })).toHaveAttribute("href", "/integrations"); // phase 5
    // A later phase: disabled, never a placeholder screen
    expect(screen.queryByRole("link", { name: /Reports/ })).toBeNull();
    expect(screen.getByText("Reports").closest("[aria-disabled]")).toHaveAttribute("aria-disabled", "true");
  });

  it("marks the current section", () => {
    render(<Sidebar items={all} />);
    expect(screen.getByRole("link", { name: "Patients" })).toHaveAttribute("aria-current", "page");
    expect(isActive("/", "/")).toBe(true);
    expect(isActive("/patients", "/")).toBe(false);
  });

  it("hides EHR Integrations in standalone mode and respects permissions", () => {
    const standalone = visibleNavItems("standalone", (p) => p !== "patient:read");
    expect(standalone.map((i) => i.key)).not.toContain("integrations");
    expect(standalone.map((i) => i.key)).not.toContain("patients");
    const noManage = visibleNavItems("hybrid", (p) => p !== "integration:manage");
    expect(noManage.map((i) => i.key)).not.toContain("integrations");
  });
});

describe("DuplicateWarning", () => {
  it("lists candidates with their match reasons", () => {
    render(
      <DuplicateWarning
        likely
        candidates={[{ id: "p1", mrn: "P000007", full_name: "Ramesh Kumar", date_of_birth: "1970-05-10",
          gender: "male", phone_last4: "1111", score: 100, reasons: ["same phone number", "same name"] }]}
      />,
    );
    expect(screen.getByText("This patient may already be registered")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Ramesh Kumar" })).toHaveAttribute("href", "/patients/p1");
    expect(screen.getByText("same phone number, same name")).toBeInTheDocument();
  });

  it("renders nothing without candidates", () => {
    const { container } = render(<DuplicateWarning likely={false} candidates={[]} />);
    expect(container).toBeEmptyDOMElement();
  });
});
