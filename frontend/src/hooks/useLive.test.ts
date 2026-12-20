import { describe, expect, it } from "vitest";
import { keys } from "./queries";
import { backoffMs, staleKeys } from "./useLive";

describe("live events", () => {
  it("invalidates the ticket, its matches and the list when analysis finishes", () => {
    const stale = staleKeys({ type: "ticket.analyzed", ticket_id: 7 });
    expect(stale).toContainEqual(keys.ticket(7));
    expect(stale).toContainEqual(keys.matches(7));
    expect(stale).toContainEqual(keys.tickets);
  });
  it("refreshes messages for replies and ignores unknown events", () => {
    expect(staleKeys({ type: "message.created", ticket_id: 3 })).toContainEqual(keys.messages(3));
    expect(staleKeys({ type: "something.else" })).toEqual([]);
  });
  it("backs off exponentially up to 30 seconds", () => {
    expect(backoffMs(0)).toBe(1000);
    expect(backoffMs(3)).toBe(8000);
    expect(backoffMs(10)).toBe(30000);
  });
});
