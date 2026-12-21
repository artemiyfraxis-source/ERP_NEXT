import { beforeEach, describe, expect, it } from "vitest";
import { DraftStore, hasUnsentDrafts } from "./formDrafts";

describe("DraftStore", () => {
  beforeEach(() => window.sessionStorage.clear());

  it("hasAny is false when empty or after the form erased its draft, true while one exists", () => {
    const store = new DraftStore(true);
    expect(store.hasAny()).toBe(false);
    store.set("u1", "requests:create", { lines: [1] });
    expect(store.hasAny()).toBe(true);
    store.delete("u1", "requests:create");
    expect(store.hasAny()).toBe(false);
  });

  it("restores the draft in a fresh store (F5), per user, and clears it on submit and on logout", () => {
    new DraftStore(true).set("u1", "requests:create", { lines: [7] });
    const reloaded = new DraftStore(true);
    expect(reloaded.get("u1", "requests:create")).toEqual({ lines: [7] });
    expect(reloaded.get("u2", "requests:create")).toBeUndefined();
    expect(reloaded.hasAny()).toBe(true);

    reloaded.delete("u1", "requests:create");
    expect(new DraftStore(true).get("u1", "requests:create")).toBeUndefined();
    expect(window.sessionStorage.getItem("erp.drafts:u1")).toBeNull();

    reloaded.set("u1", "a", 1);
    reloaded.clearUser("u1");
    expect(new DraftStore(true).get("u1", "a")).toBeUndefined();
  });

  it("keeps a non-serializable draft in memory only and survives a corrupt stored entry", () => {
    const store = new DraftStore(true);
    const cyclic: Record<string, unknown> = {};
    cyclic.self = cyclic;
    store.set("u1", "cyclic", cyclic);
    expect(store.get("u1", "cyclic")).toBe(cyclic);
    window.sessionStorage.setItem("erp.drafts:u2", "{broken");
    expect(new DraftStore(true).get("u2", "x")).toBeUndefined();
  });

  it("no provider mounted: nothing unsent", () => {
    expect(hasUnsentDrafts()).toBe(false);
  });
});
