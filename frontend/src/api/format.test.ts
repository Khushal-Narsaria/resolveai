import { describe, expect, it } from "vitest";
import { buildQuery } from "./client";
import { bytes, humanize, num, pct, relative } from "./format";

describe("format", () => {
  it("formats percentages and numbers, with a dash for missing values", () => {
    expect(pct(0.9247)).toBe("92.5%");
    expect(pct(null)).toBe("—");
    expect(num(0.76891, 3)).toBe("0.769");
    expect(num(undefined)).toBe("—");
  });
  it("humanizes codes, including the BANKING77 label with a question mark", () => {
    expect(humanize("WAITING_CUSTOMER")).toBe("Waiting customer");
    expect(humanize("reverted_card_payment?")).toBe("Reverted card payment");
  });
  it("formats sizes and relative times", () => {
    expect(bytes(512)).toBe("512 B");
    expect(bytes(2048)).toBe("2.0 KB");
    const now = Date.parse("2026-12-01T12:00:00Z");
    expect(relative("2026-12-01T10:00:00Z", now)).toMatch(/2 hours ago/);
  });
});

describe("buildQuery", () => {
  it("drops empty values and repeats arrays", () => {
    expect(buildQuery({ status: ["OPEN", "ASSIGNED"], q: "", limit: 25, cursor: undefined })).toBe("?status=OPEN&status=ASSIGNED&limit=25");
    expect(buildQuery({})).toBe("");
  });
});
