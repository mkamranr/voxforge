import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { HealthInfo } from "@/api/health";
import { BackendStatus } from "@/components/BackendStatus";

const INFO: HealthInfo = {
  status: "ok",
  version: "0.1.0",
  uptime_seconds: 12.5,
  python_version: "3.12.14",
  platform: "darwin-x86_64",
  data_dir: "/Users/example/.voxforge",
};

describe("BackendStatus", () => {
  it("renders the checking state", () => {
    render(<BackendStatus health={{ state: "checking" }} onRetry={vi.fn()} />);
    expect(screen.getByRole("status")).toHaveTextContent("Checking");
  });

  it("renders backend details when connected", () => {
    render(<BackendStatus health={{ state: "ok", info: INFO }} onRetry={vi.fn()} />);

    expect(screen.getByRole("status")).toHaveTextContent("Connected");
    expect(screen.getByText("3.12.14")).toBeInTheDocument();
    expect(screen.getByText("darwin-x86_64")).toBeInTheDocument();
    expect(screen.getByText("/Users/example/.voxforge")).toBeInTheDocument();
  });

  it("explains how to start the backend when unreachable", () => {
    render(
      <BackendStatus
        health={{ state: "unreachable", reason: "Failed to fetch" }}
        onRetry={vi.fn()}
      />,
    );

    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Not reachable");
    expect(status).toHaveTextContent("docker compose up -d");
  });

  it.each([
    [{ state: "starting" } as const, "first start builds images"],
    [{ state: "docker-missing" } as const, "Docker is not installed"],
    [{ state: "docker-stopped" } as const, "not running"],
    [{ state: "no-compose-file" } as const, "VOXFORGE_COMPOSE_FILE"],
    [{ state: "failed", detail: "port is already allocated" } as const, "already allocated"],
  ])("explains the shell's reason when it has one: %o", (startup, expected) => {
    render(
      <BackendStatus
        health={{ state: "unreachable", reason: "Failed to fetch" }}
        onRetry={vi.fn()}
        startup={startup}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(expected);
  });

  it("ignores the shell once the backend answers", () => {
    render(
      <BackendStatus
        health={{ state: "ok", info: INFO }}
        onRetry={vi.fn()}
        startup={{ state: "docker-missing" }}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Connected");
  });

  it("names both versions on a mismatch", () => {
    render(
      <BackendStatus
        health={{
          state: "incompatible",
          info: { ...INFO, version: "9.9.9" },
          expected: "0.1.0",
        }}
        onRetry={vi.fn()}
      />,
    );

    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("0.1.0");
    expect(status).toHaveTextContent("9.9.9");
  });

  it("offers retry only when retrying could help", () => {
    const { rerender } = render(
      <BackendStatus health={{ state: "ok", info: INFO }} onRetry={vi.fn()} />,
    );
    expect(screen.queryByRole("button", { name: /retry/i })).toBeNull();

    rerender(
      <BackendStatus
        health={{ state: "unreachable", reason: "down" }}
        onRetry={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });

  it("calls onRetry when the button is used", async () => {
    const onRetry = vi.fn();
    render(
      <BackendStatus
        health={{ state: "unreachable", reason: "down" }}
        onRetry={onRetry}
      />,
    );

    await userEvent.click(screen.getByRole("button", { name: /retry/i }));

    expect(onRetry).toHaveBeenCalledOnce();
  });

  // Gap G9: WCAG 2.2 AA. These are the floor, not the full audit -- axe in CI
  // arrives with the design system in M1.
  describe("accessibility", () => {
    it("announces state changes through a live region", () => {
      render(<BackendStatus health={{ state: "checking" }} onRetry={vi.fn()} />);
      expect(screen.getByRole("status")).toHaveAttribute("aria-live", "polite");
    });

    it("gives the region an accessible name", () => {
      render(<BackendStatus health={{ state: "ok", info: INFO }} onRetry={vi.fn()} />);
      expect(
        screen.getByRole("region", { name: /backend/i }),
      ).toBeInTheDocument();
    });

    it("conveys state as text, never colour alone", () => {
      render(
        <BackendStatus
          health={{ state: "unreachable", reason: "down" }}
          onRetry={vi.fn()}
        />,
      );
      expect(screen.getByRole("status").textContent.trim()).not.toBe("");
    });

    it("keeps the retry button reachable by keyboard", async () => {
      render(
        <BackendStatus
          health={{ state: "unreachable", reason: "down" }}
          onRetry={vi.fn()}
        />,
      );

      await userEvent.tab();

      expect(screen.getByRole("button", { name: /retry/i })).toHaveFocus();
    });
  });
});
