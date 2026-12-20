import { describe, expect, it } from "vitest";
import { passwordProblem } from "./LoginPage";

describe("password rule (mirrors the server)", () => {
  it("rejects short, single-case or digit-less passwords", () => {
    expect(passwordProblem("Short1")).not.toBeNull();
    expect(passwordProblem("alllowercase1")).not.toBeNull();
    expect(passwordProblem("ALLUPPERCASE1")).not.toBeNull();
    expect(passwordProblem("NoDigitsHere")).not.toBeNull();
    expect(passwordProblem("Customer-pass-2026")).toBeNull();
  });
});
