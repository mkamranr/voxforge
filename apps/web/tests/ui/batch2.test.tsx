/**
 * Batch 2 primitives: Field, Input, Select, Slider.
 *
 * Most of the weight is on Field, because it owns the ARIA wiring that
 * everything else depends on. A broken `aria-describedby` is invisible: the
 * field looks right and simply never announces its help text or its error.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Field } from "@/ui/Field";
import { Input } from "@/ui/Input";
import { Select } from "@/ui/Select";
import { Slider } from "@/ui/Slider";

describe("Field", () => {
  it("associates the label with the control", () => {
    render(
      <Field label="Voice name">{(control) => <Input {...control} />}</Field>,
    );
    expect(screen.getByLabelText("Voice name")).toBeInTheDocument();
  });

  it("focuses the control when the label is clicked", async () => {
    render(
      <Field label="Voice name">{(control) => <Input {...control} />}</Field>,
    );
    await userEvent.click(screen.getByText("Voice name"));
    expect(screen.getByLabelText("Voice name")).toHaveFocus();
  });

  it("announces the description as part of the control", () => {
    render(
      <Field label="Voice name" description="Shown on the voice card.">
        {(control) => <Input {...control} />}
      </Field>,
    );
    expect(screen.getByLabelText("Voice name")).toHaveAccessibleDescription(
      "Shown on the voice card.",
    );
  });

  it("marks the control invalid and announces the error", () => {
    render(
      <Field label="Voice name" error="Name is already taken.">
        {(control) => <Input {...control} />}
      </Field>,
    );
    const input = screen.getByLabelText("Voice name");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription("Name is already taken.");
    expect(screen.getByRole("alert")).toHaveTextContent("Name is already taken.");
  });

  it("keeps the description when an error appears", () => {
    /**
     * The bug this guards against: replacing the description with the error
     * drops the help text at exactly the moment the user most needs it.
     */
    render(
      <Field
        label="Voice name"
        description="Shown on the voice card."
        error="Name is already taken."
      >
        {(control) => <Input {...control} />}
      </Field>,
    );
    const description = screen.getByLabelText("Voice name").getAttribute("aria-describedby");
    expect(description?.split(" ")).toHaveLength(2);
    expect(screen.getByLabelText("Voice name")).toHaveAccessibleDescription(
      "Shown on the voice card. Name is already taken.",
    );
  });

  it("is not marked invalid without an error", () => {
    render(<Field label="Voice name">{(control) => <Input {...control} />}</Field>);
    expect(screen.getByLabelText("Voice name")).not.toHaveAttribute("aria-invalid");
  });

  it("marks required fields for assistive technology, not just visually", () => {
    render(
      <Field label="Voice name" required>
        {(control) => <Input {...control} />}
      </Field>,
    );
    // Queried by accessible name rather than label text: the label's text
    // content is "Voice name*", but the asterisk is aria-hidden, so the
    // computed name is just "Voice name". Asserting on the name is asserting
    // on what a screen reader actually says.
    expect(screen.getByRole("textbox", { name: "Voice name" })).toHaveAttribute(
      "aria-required",
      "true",
    );
  });

  it("hides the asterisk from screen readers", () => {
    // aria-required already conveys it; the asterisk would be read as "star".
    const { container } = render(
      <Field label="Voice name" required>
        {(control) => <Input {...control} />}
      </Field>,
    );
    expect(container.querySelector('[aria-hidden="true"]')).toHaveTextContent("*");
  });

  it("keeps the label available when visually hidden", () => {
    render(
      <Field label="Search" labelHidden>
        {(control) => <Input {...control} />}
      </Field>,
    );
    expect(screen.getByLabelText("Search")).toBeInTheDocument();
  });

  it("gives each field distinct ids", () => {
    render(
      <>
        <Field label="First">{(control) => <Input {...control} />}</Field>
        <Field label="Second">{(control) => <Input {...control} />}</Field>
      </>,
    );
    const ids = [
      screen.getByLabelText("First").id,
      screen.getByLabelText("Second").id,
    ];
    expect(new Set(ids).size).toBe(2);
  });
});

describe("Input", () => {
  it("accepts typing", async () => {
    render(<Field label="Name">{(control) => <Input {...control} />}</Field>);
    await userEvent.type(screen.getByLabelText("Name"), "Alice");
    expect(screen.getByLabelText("Name")).toHaveValue("Alice");
  });

  it("does not accept typing when disabled", async () => {
    render(
      <Field label="Name">{(control) => <Input {...control} disabled />}</Field>,
    );
    await userEvent.type(screen.getByLabelText("Name"), "Alice");
    expect(screen.getByLabelText("Name")).toHaveValue("");
  });

  it("defaults to type=text", () => {
    render(<Field label="Name">{(control) => <Input {...control} />}</Field>);
    expect(screen.getByLabelText("Name")).toHaveAttribute("type", "text");
  });
});

describe("Select", () => {
  const OPTIONS = [
    { value: "en", label: "English" },
    { value: "ar", label: "Arabic" },
    { value: "de", label: "German", disabled: true },
  ] as const;

  it("renders every option", () => {
    render(
      <Field label="Language">
        {(control) => <Select {...control} options={OPTIONS} defaultValue="en" />}
      </Field>,
    );
    expect(screen.getAllByRole("option")).toHaveLength(3);
  });

  it("reports the selected value", async () => {
    const onChange = vi.fn();
    render(
      <Field label="Language">
        {(control) => (
          <Select {...control} options={OPTIONS} defaultValue="en" onChange={onChange} />
        )}
      </Field>,
    );
    await userEvent.selectOptions(screen.getByLabelText("Language"), "ar");
    expect(screen.getByLabelText("Language")).toHaveValue("ar");
  });

  it("marks disabled options as disabled", () => {
    render(
      <Field label="Language">
        {(control) => <Select {...control} options={OPTIONS} defaultValue="en" />}
      </Field>,
    );
    expect(screen.getByRole("option", { name: "German" })).toBeDisabled();
  });

  it("hides the decorative chevron", () => {
    const { container } = render(
      <Field label="Language">
        {(control) => <Select {...control} options={OPTIONS} defaultValue="en" />}
      </Field>,
    );
    expect(container.querySelector('[aria-hidden="true"]')).toHaveTextContent("▾");
  });
});

function ControlledSlider(): React.JSX.Element {
  const [value, setValue] = useState(50);
  return (
    <Field label="Speech rate">
      {(control) => (
        <Slider
          {...control}
          min={0}
          max={100}
          step={5}
          value={value}
          valueText={`${String(value)} percent`}
          showValue
          onChange={(event) => { setValue(Number(event.target.value)); }}
        />
      )}
    </Field>
  );
}

describe("Slider", () => {
  it("exposes itself as a slider with its label", () => {
    render(<ControlledSlider />);
    expect(screen.getByRole("slider", { name: "Speech rate" })).toBeInTheDocument();
  });

  it("announces a human-readable value rather than a bare number", () => {
    render(<ControlledSlider />);
    expect(screen.getByRole("slider")).toHaveAttribute(
      "aria-valuetext",
      "50 percent",
    );
  });

  it("declares the range so the platform can step it", () => {
    /**
     * Keyboard stepping itself is covered in the Playwright suite, not here.
     * jsdom does not implement range-input interaction -- it responds to a key
     * press with "Not implemented. The result of this interaction is
     * unreliable", and a test asserting on that is worse than no test, because
     * it would pass or fail for reasons unrelated to the component.
     *
     * What is checkable here is that the platform has what it needs: the
     * attributes from which arrow keys, Home, End, and Page Up/Down derive
     * their behaviour. That is the reason this is a native input rather than a
     * div with a drag handler.
     */
    render(<ControlledSlider />);
    const slider = screen.getByRole("slider");
    expect(slider).toHaveAttribute("min", "0");
    expect(slider).toHaveAttribute("max", "100");
    expect(slider).toHaveAttribute("step", "5");
    expect(slider).toHaveAttribute("type", "range");
  });

  it("is focusable", () => {
    render(<ControlledSlider />);
    const slider = screen.getByRole("slider");
    slider.focus();
    expect(slider).toHaveFocus();
  });

  it("renders the formatted value in an output element", () => {
    render(<ControlledSlider />);
    expect(screen.getByText("50 percent").tagName).toBe("OUTPUT");
  });
});
