/* Список входа для окон выдачи («Получил»): общий ответ для fetch-заглушек тестов экранов выдачи. */
export const STAFF_PATH = "/api/auth/login-staff";
export const STAFF = [
  { id: "staff-1", name: "Иванов С.", department: "Резка" },
  { id: "staff-2", name: "Петров А.", department: "Монтаж" },
];
export const staffResponse = () => new Response(JSON.stringify({ staff: STAFF }), { status: 200, headers: { "Content-Type": "application/json" } });
