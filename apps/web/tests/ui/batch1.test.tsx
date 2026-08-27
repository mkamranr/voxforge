/**
 * Batch 1 primitives: Button, Badge, Panel, Progress.
 *
 * These test behaviour and semantics, not appearance. Appearance is covered by
 * the token contrast test and by axe against the gallery route.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";
import { Panel } from "@/ui/Panel";
import { Progress } from "@/ui/Progress";

describe("Button", () => {
  it("renders as a button with type=button by default", () => {
    render(<Button>Save</Button>);
    // Defaulting to "button" matters: inside a form, the browser default of
    // "submit" turns every incidental button into a form submission.
    expect(screen.getByRole("button", { name: "Save" })).toHaveAttribute(
      "type",
      "button",
    );
  });

  it("calls onClick", async () => {
    const onClick = vi.fn();
    render(<Button onClick={onClick}>Go</Button>);
    await userEvent.click(screen.getByRole("button"));
    expect(onClick).toHaveBeenCalledOnce();
  });

  it("is activated by Enter and Space like a native button", async () => {
    const onClick = vi.fn();
    render(<Button onClick={onClick}>Go</Button>);
    screen.getByRole("button").focus();
    await userEvent.keyboard("{Enter}");
    await userEvent.keyboard(" ");
    expect(onClick).toHaveBeenCalledTimes(2);
  });

  it.each(["primary", "secondary", "ghost", "danger"] as const)(
    "renders the %s variant",
    (variant) => {
      render(<Button variant={variant}>Label</Button>);
      expect(screen.getByRole("button", { name: "Label" })).toBeInTheDocument();
    },
  );

  describe("disabled", () => {
    it("is not clickable", async () => {
      const onClick = vi.fn();
      render(
        <Button disabled onClick={onClick}>
          Go
        </Button>,
      );
      await userEvent.click(screen.getByRole("button"));
      expect(onClick).not.toHaveBeenCalled();
    });

    it("is removed from the tab order", () => {
      render(<Button disabled>Go</Button>);
      expect(screen.getByRole("button")).toBeDisabled();
    });
  });

  describe("loading", () => {
    /**
     * The behaviour worth protecting. A `disabled` button is removed from the
     * tab order, so a button that starts loading under the user's focus drops
     * that focus to the body with no announcement. aria-disabled prevents the
     * action while keeping the user where they were.
     */
    it("stays focusable so focus is not lost mid-interaction", async () => {
      render(<Button loading>Go</Button>);
      const button = screen.getByRole("button");

      expect(button).not.toBeDisabled();
      await userEvent.tab();
      expect(button).toHaveFocus();
    });

    it("marks itself busy and disabled to assistive technology", () => {
      render(<Button loading>Go</Button>);
      const button = screen.getByRole("button");
      expect(button).toHaveAttribute("aria-busy", "true");
      expect(button).toHaveAttribute("aria-disabled", "true");
    });

    it("suppresses the click", async () => {
      const onClick = vi.fn();
      render(
        <Button loading onClick={onClick}>
          Go
        </Button>,
      );
      await userEvent.click(screen.getByRole("button"));
      expect(onClick).not.toHaveBeenCalled();
    });

    it("keeps its accessible name while busy", () => {
      render(<Button loading>Save changes</Button>);
      expect(
        screen.getByRole("button", { name: "Save changes" }),
      ).toBeInTheDocument();
    });

    it("does not report busy when also disabled", () => {
      render(
        <Button loading disabled>
          Go
        </Button>,
      );
      expect(screen.getByRole("button")).not.toHaveAttribute("aria-busy");
    });
  });

  it("gives an icon-only button an accessible name", () => {
    render(
      <Button iconOnly aria-label="More actions">
        <span aria-hidden="true">⋯</span>
      </Button>,
    );
    expect(
      screen.getByRole("button", { name: "More actions" }),
    ).toBeInTheDocument();
  });
});

describe("Badge", () => {
  it("renders its label", () => {
    render(<Badge>Draft</Badge>);
    expect(screen.getByText("Draft")).toBeInTheDocument();
  });

  it.each(["neutral", "accent", "success", "warning", "danger"] as const)(
    "renders the %s tone with its label intact",
    (tone) => {
      render(<Badge tone={tone}>Ready</Badge>);
      expect(screen.getByText("Ready")).toBeInTheDocument();
    },
  );

  it("hides the dot from assistive technology", () => {
    /**
     * Gap G9: no state conveyed by colour alone. The dot is decoration; the
     * label carries the meaning, so the dot must not be announced.
     */
    const { container } = render(
      <Badge tone="success" dot>
        Complete
      </Badge>,
    );
    expect(container.querySelector('[aria-hidden="true"]')).toBeInTheDocument();
    expect(screen.getByText("Complete")).toBeInTheDocument();
  });
});

describe("Panel", () => {
  it("renders its children", () => {
    render(<Panel>content</Panel>);
    expect(screen.getByText("content")).toBeInTheDocument();
  });

  it("becomes a labelled region when given a title", () => {
    render(<Panel title="Voices">content</Panel>);
    expect(screen.getByRole("region", { name: "Voices" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Voices" })).toBeInTheDocument();
  });

  it("is not a region without a title", () => {
    /**
     * An unlabelled region adds a stop in the landmark list that announces
     * nothing, which is worse for navigation than no landmark at all.
     */
    render(<Panel>content</Panel>);
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("gives each titled panel a distinct heading id", () => {
    render(
      <>
        <Panel title="First">a</Panel>
        <Panel title="Second">b</Panel>
      </>,
    );
    const ids = screen
      .getAllByRole("heading")
      .map((heading) => heading.getAttribute("id"));
    expect(new Set(ids).size).toBe(2);
  });

  it("renders actions alongside the title", () => {
    render(
      <Panel title="Voices" actions={<Button>Add</Button>}>
        content
      </Panel>,
    );
    expect(screen.getByRole("button", { name: "Add" })).toBeInTheDocument();
  });
});

describe("Progress", () => {
  it("exposes the value to assistive technology", () => {
    render(<Progress value={0.42} label="Downloading model" />);
    const bar = screen.getByRole("progressbar", { name: "Downloading model" });
    expect(bar).toHaveAttribute("aria-valuenow", "42");
    expect(bar).toHaveAttribute("aria-valuemin", "0");
    expect(bar).toHaveAttribute("aria-valuemax", "100");
  });

  it("omits the value entirely when indeterminate", () => {
    /**
     * Not aria-valuenow="0". Zero is a claim that no progress has been made;
     * absent is the truth, which is that the amount is unknown.
     */
    render(<Progress label="Preparing" />);
    const bar = screen.getByRole("progressbar", { name: "Preparing" });
    expect(bar).not.toHaveAttribute("aria-valuenow");
    expect(bar).not.toHaveAttribute("aria-valuemax");
  });

  it.each([
    [-1, "0"],
    [0, "0"],
    [0.5, "50"],
    [1, "100"],
    [2, "100"],
    [Number.NaN, "0"],
  ])("clamps %s to %s percent", (input, expected) => {
    render(<Progress value={input} label="Working" />);
    expect(screen.getByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      expected,
    );
  });

  it("shows a dash rather than a number when indeterminate and showing value", () => {
    render(<Progress label="Preparing" showValue />);
    expect(screen.getByText("—")).toBeInTheDocument();
  });

  it("shows the percentage when asked", () => {
    render(<Progress value={0.7} label="Working" showValue />);
    expect(screen.getByText("70%")).toBeInTheDocument();
  });
});
