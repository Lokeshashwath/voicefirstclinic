import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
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

/** The sidebar reads whether AI is real or mocked; give it the answer without a network call. */
function renderSidebar(items: ReturnType<typeof visibleNavItems>, mockNotice: string | null = null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(["ai-capabilities"], { mock_notice: mockNotice });
  return render(<QueryClientProvider client={client}><Sidebar items={items} /></QueryClientProvider>);
}

describe("Sidebar", () => {
  const all = visibleNavItems("hybrid", () => true);

  it("groups the navigation: daily work, records, clinic set-up", () => {
    renderSidebar(all);
    const nav = screen.getByRole("complementary", { name: "Main navigation" });
    const labels = within(nav).getAllByText(/^(Workspace|Records|Clinic)$/).map((el) => el.textContent);
    expect(labels).toEqual(["Workspace", "Records", "Clinic"]);
  });

  it("says plainly whether the AI is real or a development mock", () => {
    const { unmount } = renderSidebar(all);
    expect(screen.getByText("Live AI")).toBeInTheDocument();
    unmount();
    renderSidebar(all, "DEVELOPMENT ONLY — NOT REAL AI");
    expect(screen.getByText("Mock AI · development only")).toBeInTheDocument();
  });

  it("renders every organization navigation item for hybrid mode (the platform console is separate)", () => {
    renderSidebar(all);
    for (const item of NAV_ITEMS.filter((i) => !i.platformOnly)) expect(screen.getByText(item.label)).toBeInTheDocument();
    expect(screen.queryByText("Platform")).toBeNull();
  });

  it("links built features and disables future ones (no fake screens)", () => {
    renderSidebar(all);
    expect(screen.getByRole("link", { name: "Patients" })).toHaveAttribute("href", "/patients");
    expect(screen.getByRole("link", { name: "Live Translator" })).toHaveAttribute("href", "/translator"); // phase 2
    expect(screen.getByRole("link", { name: "Medical Scribe" })).toHaveAttribute("href", "/scribe"); // phase 3
    expect(screen.getByRole("link", { name: "Prescriptions" })).toHaveAttribute("href", "/prescriptions"); // phase 4
    expect(screen.getByRole("link", { name: "Discharge Summaries" })).toHaveAttribute("href", "/discharge");
    expect(screen.getByRole("link", { name: "EHR Integrations" })).toHaveAttribute("href", "/integrations"); // phase 5
    expect(screen.getByRole("link", { name: "Reports" })).toHaveAttribute("href", "/reports"); // phase 6
    expect(screen.getByRole("link", { name: "Administration" })).toHaveAttribute("href", "/admin");
  });

  it("marks the current section", () => {
    renderSidebar(all);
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
    // The plan decides too: EHR integrations hidden when the plan does not include them
    const clinicPlan = visibleNavItems("hybrid", () => true, { features: { ehr_integration: false } });
    expect(clinicPlan.map((i) => i.key)).not.toContain("integrations");
    // Platform staff see the platform console, not clinical screens
    expect(visibleNavItems(undefined, () => true, { platform: true }).map((i) => i.key)).toEqual(["platform", "settings"]);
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
