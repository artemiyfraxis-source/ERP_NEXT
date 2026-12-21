import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { DraftProvider, DraftStore, MAX_STORED_CHARS, hasUnsentDrafts } from "./formDrafts";

const V2 = "requests:form-v2";
const v2 = (n = 1) => ({ creationKey: "k", header: { project: "p" }, lines: Array.from({ length: n }, (_, i) => ({ name: `Поз ${i}` })) });
const headerOnly = { creationKey: "k", header: { project: "p" }, lines: [{ name: "", comment: " " }] };
const stored = (user = "u1") => window.sessionStorage.getItem(`erp.drafts:${user}`);

describe("DraftStore", () => {
  beforeEach(() => window.sessionStorage.clear());

  it("hasAny is false when empty or after the form erased its draft, true while one exists", () => {
    const store = new DraftStore();
    expect(store.hasAny()).toBe(false);
    store.set("u1", V2, v2());
    expect(store.hasAny()).toBe(true);
    store.delete("u1", V2);
    expect(store.hasAny()).toBe(false);
  });

  it("a header without any position does not hold the reload; an unlisted form always does", () => {
    const store = new DraftStore();
    store.set("u1", V2, headerOnly);
    expect(store.hasAny()).toBe(false);
    store.set("u1", "spec-unsaved:p1", [{ row: 1 }]);
    expect(store.hasAny()).toBe(true);
  });

  it("restores the draft in a fresh store (F5), per user, and clears it on submit and on logout", () => {
    new DraftStore(true, "b1").set("u1", V2, v2(100));
    const reloaded = new DraftStore(true, "b1");
    expect((reloaded.get<ReturnType<typeof v2>>("u1", V2))?.lines).toHaveLength(100);
    expect(reloaded.get("u2", V2)).toBeUndefined();
    expect(reloaded.hasAny()).toBe(true);

    reloaded.delete("u1", V2);
    expect(stored()).toBeNull();
    expect(new DraftStore(true, "b1").get("u1", V2)).toBeUndefined();

    reloaded.set("u1", V2, v2());
    reloaded.clearUser("u1");
    expect(stored()).toBeNull();
    expect(new DraftStore(true, "b1").get("u1", V2)).toBeUndefined();
  });

  it("persists only listed forms: a password / token / PIN form stays in memory and never reaches sessionStorage", () => {
    const store = new DraftStore(true, "b1");
    store.set("u1", "login:password", { password: "Секрет-123" });
    store.set("u1", "api-token:new", { token: "tok-abc" });
    store.set("u1", "staff:pin", { pin: "4321" });
    expect(store.get("u1", "login:password")).toEqual({ password: "Секрет-123" });
    expect(store.hasAny()).toBe(true);
    expect(stored()).toBeNull();
    store.set("u1", V2, v2());
    expect(stored()).not.toMatch(/Секрет|tok-abc|4321|login:password|staff:pin/);
  });

  it("a draft of another build is kept when the form's guard accepts it, discarded (counted) when not", () => {
    new DraftStore(true, "old").set("u1", V2, v2(3));
    const same = new DraftStore(true, "new");
    expect(same.hydrate("u1")).toBe(0);
    expect(same.get<ReturnType<typeof v2>>("u1", V2)?.lines).toHaveLength(3);

    window.sessionStorage.setItem("erp.drafts:u1", JSON.stringify({ build: "old", entries: { [V2]: { schema: "0", value: { rows: [1] } } } }));
    const changed = new DraftStore(true, "new");
    expect(changed.hydrate("u1")).toBe(1);
    expect(changed.get("u1", V2)).toBeUndefined();
    expect(stored()).toBeNull();
  });

  it("a stored entry of the same build and schema is taken as is; a broken or unknown entry never throws", () => {
    window.sessionStorage.setItem("erp.drafts:u1", "{broken");
    expect(new DraftStore(true, "b").hydrate("u1")).toBe(1);
    window.sessionStorage.setItem("erp.drafts:u2", JSON.stringify({ build: "b", entries: { "other:form": { schema: "1", value: 1 }, [V2]: null } }));
    expect(new DraftStore(true, "b").hydrate("u2")).toBe(2);
  });

  it("falls back to memory only above the size cap, and removes a stale stored copy", () => {
    const store = new DraftStore(true, "b");
    store.set("u1", V2, v2());
    expect(stored()).not.toBeNull();
    const big = { ...v2(), lines: [{ name: "x".repeat(MAX_STORED_CHARS + 10) }] };
    store.set("u1", V2, big);
    expect(stored()).toBeNull();
    expect(store.get("u1", V2)).toBe(big);
    expect(store.hasAny()).toBe(true);
  });

  it("shows a visible notice when a stored draft could not be restored", () => {
    window.sessionStorage.setItem("erp.drafts:u1", JSON.stringify({ build: "old", entries: { [V2]: { schema: "0", value: 5 } } }));
    render(<DraftProvider store={new DraftStore(true, "new")} userId="u1"><span>форма</span></DraftProvider>);
    expect(screen.getByRole("status")).toHaveTextContent("Черновик не восстановлен: форма изменилась");
  });

  it("no provider mounted: nothing unsent", () => {
    expect(hasUnsentDrafts()).toBe(false);
  });
});
