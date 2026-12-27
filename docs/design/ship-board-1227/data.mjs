// Придуманные данные в форме прода: отправка на восемь КБ с длинными обозначениями, 30+ карточек «Отгружено», почти все — без файла УПД.
const at = (days) => new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10);
const NPK = "ООО «Северные приборы»", RADIO = "АО «Радиотест»", GLORIA = "ООО «Полевая связь»";
const drawing = (tail) => `Кабельная сборка АБВГ.002.02.00000.${tail}`;
let seq = 0;

const kb = (project, item_index, over = {}) => ({ project, customer: NPK, deadline: at(9), item_index, name: "Кабельная сборка", unit: "шт", stage: "В работе", project_stage: "В работе",
  needed: "100", launched: "100", delivered: "0", accepted: "0", packed: "0", sent: "0", remaining: "100", good_id: `g-${project}-${item_index}`, good_version: 1, grn: null, location: "",
  tasks: [{ number: "ПЗ-1", status: "Запущено", site: "ЦАР", quantity: "100", delivered: "0" }], acts: [], pack_permission_remaining: "0", ...over });
const line = (project, item_index, name, quantity, grns) => { seq += 1; return { id: `l${seq}`, good_id: `g${seq}`, project, item_index, article: "", name, requested: String(quantity), picked: String(quantity), shortage: "0", unit: "шт",
  grn: grns[0] ?? null, grns }; };
const ship = (pl, lines, over = {}) => { seq += 1; return { id: `s${seq}`, number: `ОТГ-${seq}`, version: 1, created_at: `${at(-9)}T09:00:00+01:00`, status: "Упакована", customer: NPK, receiver: NPK,
  shipping_point: "г. Примерск, ул. Заводская, 5", contact: "Петров Иван", phone: "+7 900 000-00-00", terms: "ДОСТАВКА ТК", carrier: "СДЭК", deadline: null, upd_type: "БУМАГА", upd_number: "", upd_date: null, upd_url: "",
  pl_number: `PL${pl}`, dn_number: `DN${pl}`, track_number: "", track_required: true, packed_at: at(-2), shipped_at: null, manager: "", note: "", tk_note: "", places: 1, weight: "4,2", boxes: [], inherited: [],
  missing_data: [], missing_ship: ["№ УПД", "файл УПД", "трек-номер"], missing_ship_codes: ["upd_number", "upd_file", "track_number"], ready_for_track: false, ready_to_ship: false, no_upd_offered: true, delivery_snapshot_at: null, lines, ...over }; };

const eight = [["КБ1", "203.00", 80, ["ГП.26.0000116"]], ["КБ4", "208.00", 4, ["ГП.26.0000115"]], ["КБ8", "220.00", 20, ["ГП.26.0000113"]], ["КБ12", "224.00", 63, ["ГП.26.0000110", "ГП.26.0000124"]],
  ["КБ2", "206.00", 20, ["ГП.26.0000127"]], ["КБ7", "214.00", 2, ["ГП.26.0000129"]], ["КБ10", "222.00", 30, ["ГП.26.0000128"]], ["КБ11", "223.00", 49, ["ГП.26.0000138"]]];
const LONG = ["Кабельная сборка 510211000 — 510211000 30AWG 50 мм", "Кабельная сборка RP-SMA (вилка) — RP-SMA (розетка) RG58 0,3 м", "Кабельная сборка высоковольтная Banana 4 мм — НК 2,5-6, 1250 мм", "Жгут питания блока управления", drawing("415.00")];

/** `five` — работа есть на каждой стадии; `work` — «Принято» пусто, как бывает чаще. */
export function board(state) {
  seq = 0;
  const rows = [
    kb("915К.5", "КБ1", { customer: "ИП Образцов А. Л.", name: "Кабельная сборка Основная плата. Пульт (Ш4)", stage: "Готово", project_stage: "Готово", needed: "90", accepted: "80", packed: "80", sent: "80", remaining: "10", deadline: at(1) }),
    kb("913К.11", "КБ1", { customer: RADIO, name: "Кабельная сборка GHR-04V-S — GHR-04V-S UL1061 28AWG 200 мм", stage: "Готово", project_stage: "Готово", needed: "1000", accepted: "300", packed: "300", sent: "300", remaining: "700", delivered: "350", deadline: at(3) }),
    ...["203.00", "206.00", "208.00", "214.00", "220.00", "222.00"].map((tail, index) => kb("963К.1", `КБ${index + 1}`, { name: drawing(tail) })),
    ...["07181.200.00", "07181.100.00", "03400.400"].map((tail, index) => kb("963К.3", `КБ${index + 1}`, { name: `Кабельная сборка АБВГ.004.01.${tail}`, deadline: at(20) })),
    ...(state === "five" ? [kb("910К.2", "КБ2", { customer: RADIO, name: "Жгут питания стойки", stage: "Принято складом", project_stage: "Принято складом", needed: "40", accepted: "40", remaining: "0", acts: [{ grn: "ГП.26.0000141", quantity: "40", received_at: at(-1), location: "Б2", taken: "0", shipped: "0" }], grn: "ГП.26.0000141" }),
      kb("910К.2", "КБ3", { customer: RADIO, name: "Жгут питания блока", stage: "Принято складом", project_stage: "Принято складом", needed: "15", accepted: "15", remaining: "0", pack_permission_remaining: "15", pack_allowed: true, acts: [{ grn: "ГП.26.0000142", quantity: "15", received_at: at(-1), location: "Б2", taken: "0", shipped: "0" }], grn: "ГП.26.0000142" })] : []),
  ];
  const shipments = [
    ship("963К.1-9", eight.map(([index, tail, count, grns]) => line("963К.1", index, drawing(tail), count, grns)), { deadline: at(1) }),
    ship("963К.2-8", [line("963К.2", "КБ14", drawing("430.00"), 1, ["ГП.26.0000135"]), line("963К.2", "КБ16", drawing("501.00"), 20, ["ГП.26.0000133"])],
      { terms: null, carrier: "", shipping_point: "", phone: "", upd_type: null, missing_ship: ["условия доставки", "телефон получателя", "адрес доставки", "тип УПД"], missing_ship_codes: ["terms", "phone", "shipping_point", "upd_type"], track_required: false }),
    ship("946К.4-1", [line("946К.4", "КБ1", "USB-A (вилка) — USB-A (вилка), кабель CCC-4G, 1 м", 2, ["ГП.26.0000126"])], { customer: GLORIA, receiver: GLORIA, upd_number: "640", upd_url: "/f/upd.pdf", missing_ship: ["трек-номер"], missing_ship_codes: ["track_number"], ready_for_track: true }),
    ...[["946К.2-2", "КБ7", LONG[1], 9, "635"], ["946К.2-1", "КБ6", "USB-A (вилка) — USB-A (вилка), кабель CCC-4G, 1 м", 3, "635"], ["946К.3-1", "КБ1", "USB-A (вилка) — USB-A (розетка), 2 м", 2, "636"]].map(([pl, index, name, count, upd]) =>
      ship(pl, [line(pl.split("-")[0], index, name, count, [`ГП.26.00001${20 + count}`])], { customer: GLORIA, receiver: GLORIA, upd_number: upd, upd_url: "/f/upd.pdf", track_number: "1048237716", missing_ship: [], missing_ship_codes: [], ready_to_ship: true })),
    ship("913К.4-1", [line("913К.4", "КБ1", LONG[3], 12, ["ГП.26.0000101"])], { customer: RADIO, status: "Отгружена", shipped_at: at(-6), track_number: "1048230001" }),
    ...Array.from({ length: 27 }, (_, index) => ship(`${930 + index}К.1-1`, index % 4 === 3 ? ["203.00", "206.00", "208.00"].map((tail, n) => line(`${930 + index}К.1`, `КБ${n + 1}`, drawing(tail), 10, [])) : [line(`${930 + index}К.1`, "КБ1", LONG[index % 5], 10, [])],
      { customer: [NPK, RADIO, GLORIA][index % 3], status: "Отгружена", upd_type: index % 5 ? "БУМАГА" : "ЭДО", upd_number: String(600 - index), shipped_at: at(-1 - index), track_number: "1048230002" })),
    ...Array.from({ length: 6 }, (_, index) => ship(`${980 + index}К.1-1`, [line(`${980 + index}К.1`, "КБ1", LONG[3], 10, [])], { customer: RADIO, status: "Закрыта", upd_number: String(500 - index), upd_url: "/f/upd.pdf", shipped_at: at(-3 - index), track_number: "1048230003", missing_ship: [], missing_ship_codes: [] })),
  ];
  return { rows, shipments };
}
