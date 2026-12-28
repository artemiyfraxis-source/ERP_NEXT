import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterEach, beforeAll } from "vitest";
import { resetGeneratorRefs } from "../TcGenerator";
import { preloadParts } from "../lazySection";
import { lazyParts } from "./lazyParts";

// findBy*/waitFor ждут 1 с по умолчанию — под нагрузкой полного прогона тяжёлые экраны (генератор) не успевают.
configure({ asyncUtilTimeout: 5000 });

afterEach(() => { cleanup(); resetGeneratorRefs(); });

// Окна и вкладки из своих кусков (ЭТК, генератор, карточки станков) тесты открывают тем же щелчком: куски, объявленные
// импортированными модулями, скачаны заранее. Без этого — `lazyParts.ahead = false` (lazyWindows.test.tsx и соседи).
beforeAll(async () => { if (lazyParts.ahead) await preloadParts(); });
