import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import {
  UAESourceBindings,
  UAEComplianceCalendar,
} from "@/features/uae-source-bindings";
const mocks = vi.hoisted(() => ({
  run: vi.fn().mockResolvedValue({ id: "result" }),
  error: false,
}));
vi.mock("@/hooks/use-api", () => ({
  useAPI: () => ({
    data: { version: 7, body: { financial_tables: [{ price: "125.50" }] } },
    error: mocks.error ? new Error("Scope removed") : undefined,
  }),
  useAction: () => ({ mutateAsync: mocks.run, isPending: false }),
}));
describe("Approved source field mapping", () => {
  it("retains a field path and approved version and disables revoked sources", () => {
    const bind = vi.fn();
    render(
      <UAESourceBindings
        eid="e"
        caseId={188}
        rows={[{ reference: "ROW-1" }]}
        fields={[
          { name: "unit_price", type: "n" },
          { name: "old_source_id", type: "u" },
        ]}
        sources={[
          { id: "approved", reference: "APP", status: "APPROVED" },
          { id: "draft", reference: "DRAFT", status: "IN_PROGRESS" },
        ]}
        onBind={bind}
      />,
    );
    expect(
      screen.queryByRole("option", { name: "DRAFT" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("option", { name: "old source id" }),
    ).not.toBeInTheDocument();
    for (const [label, value] of [
      ["Target row", "ROW-1"],
      ["Target field", "unit_price"],
      ["Approved source", "approved"],
      ["Source field", JSON.stringify(["financial_tables", 0, "price"])],
    ])
      fireEvent.change(screen.getByRole("combobox", { name: label }), {
        target: { value },
      });
    fireEvent.click(
      screen.getByRole("checkbox", { name: "This field is a monetary amount" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Use approved value" }));
    expect(bind).toHaveBeenCalledWith(
      {
        row_reference: "ROW-1",
        field: "unit_price",
        source_id: "approved",
        source_version: 7,
        path: ["financial_tables", 0, "price"],
        currency: "AED",
      },
      "125.50",
    );
  });
  it("builds an explicit-date UAE calendar through the typed action", async () => {
    render(<UAEComplianceCalendar eid="e" canRun={true} onResult={vi.fn()} />);
    const button = screen.getByRole("button", {
      name: "Build authorized compliance calendar",
    });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Calendar assessment date"), {
      target: { value: "2026-11-04" },
    });
    fireEvent.click(button);
    await waitFor(() =>
      expect(mocks.run).toHaveBeenCalledWith(
        expect.objectContaining({
          path: "ai/engagements/e/use-cases/46/actions",
          body: expect.objectContaining({
            action: "compliance-calendar",
            payload: { as_of: "2026-11-04" },
          }),
        }),
      ),
    );
  });
});
