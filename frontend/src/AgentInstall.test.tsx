import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AgentInstall } from "./AgentInstall";
import { ApiError, warehouseApi, type Principal } from "./api";
import { setRightsPrincipal } from "./rights";

const ISSUED = { command: "test-command", expires_at: "", valid_minutes: 15, pc_name: "SKLAD-1" };
const level = (access_level: string) => setRightsPrincipal({
  user: { id: "u", email: "", name: "", department: "" }, roles: [access_level], access_level, permissions: { scan: "edit" } } as Principal);
const name = () => screen.getByLabelText(/Имя ПК/);
const issue = () => fireEvent.click(screen.getByRole("button", { name: /Выпустить/ }));

afterEach(() => { cleanup(); setRightsPrincipal(null); vi.restoreAllMocks(); });

it("nothing is issued on opening; the command is asked for the named PC and drops when the name changes", async () => {
  level("storekeeper");
  const token = vi.spyOn(warehouseApi, "scanAgentInstallToken").mockResolvedValue(ISSUED);
  const list = vi.spyOn(warehouseApi, "scanAgents");
  render(<AgentInstall />);
  issue();
  expect(screen.getByRole("alert")).toHaveTextContent("Укажите имя ПК");
  expect(token).not.toHaveBeenCalled();
  fireEvent.change(name(), { target: { value: " sklad-1 " } }); issue();
  expect(await screen.findByTestId("scan-agent-command")).toHaveTextContent("test-command");
  expect(token).toHaveBeenCalledExactlyOnceWith("sklad-1", false);
  expect(screen.getByText(/действует 15 мин, один раз, только на этом ПК/)).toHaveTextContent("SKLAD-1");
  fireEvent.change(name(), { target: { value: "SKLAD-2" } });
  expect(screen.queryByTestId("scan-agent-command")).toBeNull();
  // Список ПК и «Стенд ВАЦ» — администратору.
  expect(list).not.toHaveBeenCalled();
  expect(screen.queryByRole("checkbox")).toBeNull();
});

it("the administrator sees which PCs keep an old key, fills the name from the row and marks the bench", async () => {
  level("superadmin");
  const pc = { version: "2.16.0", last_seen: "2026-12-23T10:00:00" };
  vi.spyOn(warehouseApi, "scanAgents").mockResolvedValue({ agents: [], pcs: [
    { ...pc, pc: "OTK-1", live: true, old_key: true }, { ...pc, pc: "SKLAD-1", live: false, old_key: false }] });
  const token = vi.spyOn(warehouseApi, "scanAgentInstallToken").mockResolvedValue({ ...ISSUED, pc_name: "OTK-1" });
  render(<AgentInstall />);
  const old = await screen.findByRole("row", { name: /OTK-1/ });
  expect(old).toHaveTextContent("старый ключ — переустановите");
  expect(screen.getByRole("row", { name: /SKLAD-1/ })).toHaveTextContent("нет связи");
  expect(screen.getByRole("row", { name: /SKLAD-1/ })).toHaveTextContent("действует");
  fireEvent.click(within(old).getByRole("button", { name: "Переустановить на OTK-1" }));
  expect(name()).toHaveValue("OTK-1");
  fireEvent.click(screen.getByRole("checkbox", { name: /Стенд ВАЦ/ })); issue();
  await waitFor(() => expect(token).toHaveBeenCalledExactlyOnceWith("OTK-1", true));
});

it("an answer of the previous server without the PC list leaves the window working", async () => {
  level("superadmin");
  vi.spyOn(warehouseApi, "scanAgents").mockResolvedValue({ agents: [] });
  vi.spyOn(warehouseApi, "scanAgentInstallToken").mockResolvedValue({ command: "old-command", expires_at: "", valid_minutes: 60 });
  render(<AgentInstall />);
  fireEvent.change(name(), { target: { value: "SKLAD-1" } }); issue();
  expect(await screen.findByText("old-command")).toBeTruthy();
  expect(screen.queryByRole("table")).toBeNull();
});

it("a refusal says why in the server's words", async () => {
  level("storekeeper");
  vi.spyOn(warehouseApi, "scanAgentInstallToken").mockRejectedValue(new ApiError("Агент устанавливается только по https", 409));
  render(<AgentInstall />);
  fireEvent.change(name(), { target: { value: "SKLAD-1" } }); fireEvent.keyDown(name(), { key: "Enter" });
  expect(await screen.findByRole("alert")).toHaveTextContent("только по https");
});
