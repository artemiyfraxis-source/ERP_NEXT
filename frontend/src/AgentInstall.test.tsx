import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AgentInstall } from "./AgentInstall";
import { ApiError, warehouseApi, type AgentPc, type Principal } from "./api";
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
  const list = vi.spyOn(warehouseApi, "agentPcs");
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

const PC: AgentPc = { pc: "SKLAD-1", version: "2.16.0", live: true, last_seen: "2026-12-23T10:00:00+01:00", bench: false, old_key: false, unused: false, repeatable: false, reinstall: true,
  key_state: "active", expires_at: "2027-03-23T09:00:00+00:00", days_left: 90 };
const list = (pcs: Partial<AgentPc>[], bench_ready = true) =>
  vi.spyOn(warehouseApi, "agentPcs").mockResolvedValue({ pcs: pcs.map((pc) => ({ ...PC, ...pc })), bench_ready });
const row = (pc: string) => screen.findByRole("row", { name: new RegExp(pc) });

it("the administrator sees which PCs keep an old key, fills the name from the row; the bench PC comes marked", async () => {
  level("superadmin");
  list([{ pc: "OTK-1", old_key: true, bench: true }, { pc: "OFFICE-3", old_key: true }, {}]);
  const token = vi.spyOn(warehouseApi, "scanAgentInstallToken").mockResolvedValue({ ...ISSUED, pc_name: "OTK-1" });
  render(<AgentInstall />);
  expect(await row("OFFICE-3")).toHaveTextContent("старый ключ — переустановите");
  expect(await row("OFFICE-3")).toHaveTextContent("до 23.03.2027"); // и у старого ключа есть срок
  expect(await row("SKLAD-1")).toHaveTextContent("действует");
  fireEvent.click(within(await row("OTK-1")).getByRole("button", { name: "Переустановить на OTK-1" }));
  expect(name()).toHaveValue("OTK-1");
  expect(screen.getByRole("checkbox", { name: /Стенд ВАЦ/ })).toBeChecked(); issue();
  await waitFor(() => expect(token).toHaveBeenCalledExactlyOnceWith("OTK-1", true));
  fireEvent.click(within(await row("SKLAD-1")).getByRole("button"));
  expect(screen.getByRole("checkbox", { name: /Стенд ВАЦ/ })).not.toBeChecked();
});

it("before the bench right exists the bench PC is offered no reinstall and no mark", async () => {
  level("superadmin");
  list([{ pc: "OTK-1", old_key: true, bench: true, reinstall: false }, {}], false);
  render(<AgentInstall />);
  const bench = await row("OTK-1");
  expect(bench).toHaveTextContent("ПК стенда ВАЦ: переустановка — после включения права");
  expect(within(bench).queryByRole("button")).toBeNull();
  expect(within(await row("SKLAD-1")).getByRole("button")).toBeEnabled();
  expect(screen.queryByRole("checkbox")).toBeNull();
});

it("a key near its end is marked from two weeks, a dead one says why the PC is silent", async () => {
  level("superadmin");
  const dead = { live: false, days_left: null };
  list([{ pc: "TWO-WEEKS", days_left: 14 }, { pc: "LATER", days_left: 15 }, { pc: "ONE-DAY", days_left: 1 }, { pc: "TODAY", days_left: 0, old_key: true },
    { ...dead, pc: "EXPIRED", key_state: "expired" }, { ...dead, pc: "REVOKED", key_state: "revoked" },
    { ...dead, pc: "NO-ISSUER", key_state: "issuer_closed" }, { ...dead, pc: "NO-KEY", key_state: "none", expires_at: null }, { pc: "OFF", live: false }]);
  render(<AgentInstall />);
  const soon = within(await row("TWO-WEEKS")).getByText("истекает через 14 дней");
  expect(soon).toHaveClass("tone-warn");
  expect(await row("LATER")).toHaveTextContent("до 23.03.2027");
  expect(await row("ONE-DAY")).toHaveTextContent("истекает через 1 день");
  expect(await row("TODAY")).toHaveTextContent("истекает сегодня");
  expect(within(await row("EXPIRED")).getByText("истёк")).toHaveClass("tone-danger");
  expect(await row("EXPIRED")).toHaveTextContent("не на связи: ключ истёк");
  expect(await row("REVOKED")).toHaveTextContent("не на связи: ключ отозван");
  expect(await row("NO-ISSUER")).toHaveTextContent("не на связи: ключ не принимается");
  expect(await row("NO-ISSUER")).toHaveTextContent("выпустивший сотрудник отключён");
  expect(await row("NO-KEY")).toHaveTextContent("не на связи: нет ключа");
  expect(await row("OFF")).not.toHaveTextContent("не на связи:");
  for (const pc of ["EXPIRED", "REVOKED", "NO-ISSUER", "NO-KEY"]) expect(await row(pc)).not.toHaveTextContent("действует");
});

it("a bench PC whose key has failed is offered the way back even before the right; another name drops the mark", async () => {
  level("superadmin");
  list([{ pc: "OTK-1", bench: true, live: false, key_state: "expired", days_left: null }], false);
  const token = vi.spyOn(warehouseApi, "scanAgentInstallToken").mockResolvedValue({ ...ISSUED, pc_name: "OTK-1" });
  render(<AgentInstall />);
  fireEvent.click(within(await row("OTK-1")).getByRole("button", { name: "Переустановить на OTK-1" })); issue();
  await waitFor(() => expect(token).toHaveBeenLastCalledWith("OTK-1", true));
  fireEvent.change(name(), { target: { value: "SKLAD-1" } }); issue();
  await waitFor(() => expect(token).toHaveBeenLastCalledWith("SKLAD-1", false));
});

it.each([["vna-old", /ключ прежнего вида на 90 дней/], ["vna", /право управлять анализатором/]] as const)(
  "a typed name of the bench PC gives its command and says what key it is (%s), with the list not loaded too", async (key_kind, text) => {
    level("superadmin");
    vi.spyOn(warehouseApi, "agentPcs").mockRejectedValue(new ApiError("Ошибка сервера", 500));
    vi.spyOn(warehouseApi, "scanAgentInstallToken").mockResolvedValue({ ...ISSUED, pc_name: "OTK-1", key_kind });
    render(<AgentInstall />);
    await screen.findByRole("alert");
    expect(screen.getByRole("checkbox", { name: /Стенд ВАЦ/ })).toBeEnabled(); // новый ПК стенда можно отметить и без списка
    fireEvent.change(name(), { target: { value: "OTK-1" } }); issue();
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.getByTestId("scan-agent-command")).toHaveTextContent("test-command");
  });

it("a key the PC has not come with says what to do", async () => {
  level("superadmin");
  list([{ pc: "NEW-1", live: false, unused: true, repeatable: true, version: "", last_seen: null }, { pc: "LATE-2", live: false, unused: true },
    { pc: "SWITCHING", live: true, unused: true }]);
  render(<AgentInstall />);
  expect(await row("NEW-1")).toHaveTextContent("ключ выдан, агент не выходил на связь — повторите команду на ПК");
  expect(await row("LATE-2")).toHaveTextContent("ключ выдан, агент не выходил на связь — выпустите новую команду");
  expect(await row("SWITCHING")).toHaveTextContent("действует");
});

it.each([["a 500", new ApiError("Ошибка сервера", 500)], ["no network", new TypeError("Failed to fetch")]])(
  "%s in the PC list is an error with «Повторить», not an empty list", async (_case, reason) => {
    level("superadmin");
    const pcs = vi.spyOn(warehouseApi, "agentPcs").mockRejectedValueOnce(reason).mockResolvedValueOnce({ pcs: [PC], bench_ready: false });
    render(<AgentInstall />);
    fireEvent.click(within(await screen.findByRole("alert")).getByRole("button", { name: "Повторить" }));
    expect(await row("SKLAD-1")).toHaveTextContent("действует");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(pcs).toHaveBeenCalledTimes(2);
  });

it("a server without the PC list leaves the window working", async () => {
  level("superadmin");
  vi.spyOn(warehouseApi, "agentPcs").mockRejectedValue(new ApiError("Not Found", 404));
  vi.spyOn(warehouseApi, "scanAgentInstallToken").mockResolvedValue({ command: "old-command", expires_at: "", valid_minutes: 60 });
  render(<AgentInstall />);
  fireEvent.change(name(), { target: { value: "SKLAD-1" } }); issue();
  expect(await screen.findByText("old-command")).toBeTruthy();
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("a refusal says why in the server's words", async () => {
  level("storekeeper");
  const token = vi.spyOn(warehouseApi, "scanAgentInstallToken").mockRejectedValue(new ApiError("Агент устанавливается только по https", 409));
  render(<AgentInstall />);
  fireEvent.change(name(), { target: { value: "SKLAD-1" } }); fireEvent.keyDown(name(), { key: "Enter" });
  expect(await screen.findByRole("alert")).toHaveTextContent("только по https");
  token.mockRejectedValue(new ApiError("Это ПК стенда ВАЦ — команду выпускает суперадминистратор", 403));
  fireEvent.change(name(), { target: { value: "OTK-1" } }); issue();
  expect(await screen.findByRole("alert")).toHaveTextContent("Это ПК стенда ВАЦ — команду выпускает суперадминистратор");
});
