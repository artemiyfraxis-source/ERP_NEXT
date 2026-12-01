import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { PackDecision } from "./PackingPermissionWindow";
import { setRightsPrincipal } from "./rights";

const person = (permissions: Principal["permissions"]) => ({ user: { id: "u1", email: "k@example.test", name: "Сотрудник", department: "Склад" },
  roles: ["storekeeper"], access_level: "storekeeper", permissions }) as Principal;
afterEach(() => { cleanup(); setRightsPrincipal(null); vi.unstubAllGlobals(); });

it("«Отгрузка — склад» на правку даёт редактируемое решение упаковки; просмотр и чужой раздел — нет", () => {
  const label = (permissions: Principal["permissions"], editable = true) => {
    setRightsPrincipal(person(permissions));
    const view = render(<PackDecision project="П" editable={editable} />);
    const text = screen.getByRole("button").textContent;
    view.unmount();
    return text;
  };
  expect(label({ shipping_goods: "edit", shipping: "view" })).toBe("Разрешить упаковку по КБ");
  expect(label({ shipping: "edit" })).toBe("Разрешить упаковку по КБ");
  expect(label({ shipping_goods: "view", shipping: "view" })).toBe("Разрешения упаковки по КБ");
  expect(label({ shipping_goods: "edit" }, false)).toBe("Разрешения упаковки по КБ");
});
