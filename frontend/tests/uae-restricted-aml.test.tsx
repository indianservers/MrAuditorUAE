import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { UAERestrictedAML } from "@/features/uae-restricted-aml";
const mocks = vi.hoisted(() => ({
  run: vi.fn(),
  revoked: false,
  refetch: vi.fn(),
}));
vi.mock("@/hooks/use-api", () => ({
  useCan: () => true,
  useAction: () => ({ mutateAsync: mocks.run, isPending: false }),
  useAPI: (path: string) => ({
    isLoading: false,
    error: mocks.revoked ? new Error("Access revoked") : undefined,
    refetch: mocks.refetch,
    data: path.endsWith("/audit/team")
      ? {
          items: [
            {
              user_id: "reviewer",
              email: "reviewer@synthetic.example",
              active: true,
            },
          ],
        }
      : { items: [] },
  }),
}));
vi.mock("@/stores/workspace", () => ({ useScope: () => "tenant" }));
vi.mock("@/lib/api/client", () => ({ apiResponse: vi.fn() }));
describe("Private UAE onboarding", () => {
  beforeEach(() => {
    mocks.revoked = false;
    mocks.run.mockReset();
    mocks.run.mockResolvedValue({ id: "private-case" });
  });
  it("collects explicit private scope and facts through the restricted API", async () => {
    render(
      <UAERestrictedAML
        eid="e"
        sources={[
          { id: "policy", reference: "Approved policy", status: "APPROVED" },
        ]}
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Private onboarding due diligence" }),
    ).toBeVisible();
    fireEvent.change(screen.getByLabelText("Private reference"), {
      target: { value: "CDD-SYN" },
    });
    fireEvent.change(screen.getByLabelText("Private title"), {
      target: { value: "Synthetic private review" },
    });
    fireEvent.change(screen.getByLabelText("Designated independent reviewer"), {
      target: { value: "reviewer" },
    });
    fireEvent.change(screen.getByLabelText("AML jurisdiction framework"), {
      target: { value: "ADGM" },
    });
    fireEvent.change(screen.getByLabelText("AML named jurisdiction"), {
      target: { value: "ADGM" },
    });
    fireEvent.change(screen.getByLabelText("Adopted onboarding policy"), {
      target: { value: "policy" },
    });
    fireEvent.change(screen.getByLabelText("Private risk assessment"), {
      target: { value: "Synthetic reviewed risk facts" },
    });
    fireEvent.change(screen.getByLabelText("Private decision rationale"), {
      target: { value: "Synthetic escalation for reviewer" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Create restricted draft" }),
    );
    await waitFor(() =>
      expect(mocks.run).toHaveBeenCalledWith(
        expect.objectContaining({
          path: "ai/engagements/e/restricted-aml",
          body: expect.objectContaining({
            reviewer_id: "reviewer",
            facts: expect.objectContaining({
              framework: "ADGM",
              screening_reviewed: false,
              proposed_decision: "unresolved",
            }),
          }),
        }),
      ),
    );
  });
  it("hides the private workspace when access is revoked", () => {
    mocks.revoked = true;
    render(<UAERestrictedAML eid="e" sources={[]} />);
    expect(
      screen.queryByLabelText("Private risk assessment"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Create restricted draft" }),
    ).not.toBeInTheDocument();
  });
});
